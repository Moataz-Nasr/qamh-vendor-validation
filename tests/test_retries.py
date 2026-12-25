"""Offline unit tests for retry backoff, non-retryable 400, daily quota stop, caching, and logging."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from src.llm_client import (
    DailyQuotaExhaustedError,
    GeminiClient,
    NonRetryableAPIError,
    RequestBudgetExceededError,
)


class FakeAPIError(Exception):
    def __init__(self, code: int, message: str) -> None:
        super().__init__(message)
        self.code = code


def _make_fake_response(text: str = '{"ok": true}', prompt_tokens: int = 100, output_tokens: int = 40, thinking_tokens: int = 10) -> Any:
    return SimpleNamespace(
        text=text,
        candidates=[
            SimpleNamespace(
                content={
                    "role": "model",
                    "parts": [{"text": text}],
                }
            )
        ],
        usage_metadata=SimpleNamespace(
            prompt_token_count=prompt_tokens,
            candidates_token_count=output_tokens,
            thoughts_token_count=thinking_tokens,
        ),
    )


def _make_test_config() -> dict[str, Any]:
    return {
        "model": "gemini-3.5-flash-lite",
        "timeout_seconds": 30,
        "rpm_limit": 12,
        "retry": {"max_attempts": 4, "backoff_seconds": [2, 4, 8]},
        "max_total_requests": 60,
        "pricing": {"input_per_1m_usd": 0.30, "output_per_1m_usd": 2.50},
        "exchange_rate_egp_per_usd": 50.0,
        "timezone": "Africa/Cairo",
        "paths": {
            "cache_dir": "out/cache",
            "log_file": "logs/llm_calls.jsonl",
        },
    }


def test_retries_twice_then_succeeds_and_caches(tmp_path: Path) -> None:
    calls = 0
    sleeps: list[float] = []
    now = [0.0]

    def fake_clock() -> float:
        now[0] += 0.05
        return now[0]

    def fake_sleep(seconds: float) -> None:
        sleeps.append(seconds)
        now[0] += seconds

    def fake_call(contents: list[Any], config: Any) -> Any:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise FakeAPIError(429, "429 RESOURCE_EXHAUSTED rate limit per minute")
        if calls == 2:
            raise FakeAPIError(503, "503 UNAVAILABLE backend busy")
        return _make_fake_response(prompt_tokens=1000, output_tokens=200, thinking_tokens=50)

    client = GeminiClient(
        config=_make_test_config(),
        base_dir=tmp_path,
        call_fn=fake_call,
        sleep_fn=fake_sleep,
        clock_fn=fake_clock,
    )

    result = client.generate(
        registration_id="REG-001",
        step="round_0",
        file_content="sample registration text",
        prompt_version="extract_v1",
        tool_round=0,
        tool_results=[],
        contents=["hello"],
        config={},
    )

    assert calls == 3
    assert client.requests_made == 3
    assert result.cache_hit is False
    assert result.input_tokens == 1000
    assert result.output_tokens == 250  # 200 candidates + 50 thinking
    assert result.thinking_tokens == 50
    # Verify exponential backoff delays (2s after attempt 1, 4s after attempt 2; throttling may add remaining gap)
    assert 2.0 in sleeps
    assert 4.0 in sleeps
    # Cost check: 1000 * 0.30/1M + 250 * 2.50/1M = 0.0003 + 0.000625 = 0.000925 USD
    assert result.cost_usd == pytest.approx(0.000925)
    assert result.cost_egp == pytest.approx(0.04625)

    # Verify log recorded all 3 attempts (2 failed + 1 ok)
    log_lines = [json.loads(line) for line in (tmp_path / "logs" / "llm_calls.jsonl").read_text(encoding="utf-8").splitlines()]
    assert len(log_lines) == 3
    assert [e["status"] for e in log_lines] == ["error_429", "error_503", "ok"]
    assert [e["attempt"] for e in log_lines] == [1, 2, 3]

    # Second identical call MUST hit cache with 0 API requests and 0 cost
    cached = client.generate(
        registration_id="REG-001",
        step="round_0",
        file_content="sample registration text",
        prompt_version="extract_v1",
        tool_round=0,
        tool_results=[],
        contents=["hello"],
        config={},
    )
    assert calls == 3
    assert cached.cache_hit is True
    assert cached.cost_usd == 0.0
    assert cached.cost_egp == 0.0


def test_never_retries_400(tmp_path: Path) -> None:
    calls = 0

    def fake_call(contents: list[Any], config: Any) -> Any:
        nonlocal calls
        calls += 1
        raise FakeAPIError(400, "400 INVALID_ARGUMENT malformed schema")

    client = GeminiClient(
        config=_make_test_config(),
        base_dir=tmp_path,
        call_fn=fake_call,
        sleep_fn=lambda _: None,
    )

    with pytest.raises(NonRetryableAPIError):
        client.generate(
            registration_id="REG-001",
            step="round_0",
            file_content="bad request",
            prompt_version="extract_v1",
            tool_round=0,
            tool_results=[],
            contents=["hello"],
            config={},
        )

    assert calls == 1


def test_daily_quota_error_stops_without_retrying(tmp_path: Path) -> None:
    calls = 0

    def fake_call(contents: list[Any], config: Any) -> Any:
        nonlocal calls
        calls += 1
        raise FakeAPIError(429, "Quota exceeded: GenerateRequestsPerDayPerProjectPerModel-FreeTier")

    client = GeminiClient(
        config=_make_test_config(),
        base_dir=tmp_path,
        call_fn=fake_call,
        sleep_fn=lambda _: None,
    )

    with pytest.raises(DailyQuotaExhaustedError):
        client.generate(
            registration_id="REG-001",
            step="round_0",
            file_content="quota test",
            prompt_version="extract_v1",
            tool_round=0,
            tool_results=[],
            contents=["hello"],
            config={},
        )

    assert calls == 1


def test_request_budget_cap_enforced(tmp_path: Path) -> None:
    cfg = _make_test_config()
    cfg["max_total_requests"] = 1
    calls = 0

    def fake_call(contents: list[Any], config: Any) -> Any:
        nonlocal calls
        calls += 1
        return _make_fake_response()

    client = GeminiClient(
        config=cfg,
        base_dir=tmp_path,
        call_fn=fake_call,
        sleep_fn=lambda _: None,
    )

    client.generate(
        registration_id="REG-001",
        step="round_0",
        file_content="first",
        prompt_version="extract_v1",
        tool_round=0,
        tool_results=[],
        contents=["a"],
        config={},
    )
    with pytest.raises(RequestBudgetExceededError):
        client.generate(
            registration_id="REG-002",
            step="round_0",
            file_content="second",
            prompt_version="extract_v1",
            tool_round=0,
            tool_results=[],
            contents=["b"],
            config={},
        )
    assert calls == 1
