"""Single Gemini API client with throttling, retries, disk caching, budget cap, and JSONL logging."""

from __future__ import annotations

import hashlib
import json
import os
import re
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Optional
from zoneinfo import ZoneInfo

from dotenv import load_dotenv

DEFAULT_CONFIG_PATH = Path(__file__).resolve().parent.parent / "config.json"


class DailyQuotaExhaustedError(RuntimeError):
    """Raised when the Gemini API reports that the daily request quota is exhausted."""


class RequestBudgetExceededError(RuntimeError):
    """Raised when sending another live API request would exceed max_total_requests."""


class NonRetryableAPIError(RuntimeError):
    """Raised for HTTP 400 or other non-retryable client errors."""


def load_config(config_path: Optional[Path] = None) -> dict[str, Any]:
    path = config_path or DEFAULT_CONFIG_PATH
    with path.open(encoding="utf-8") as f:
        return json.load(f)


def compute_cache_key(
    *,
    file_content: str,
    prompt_version: str,
    model: str,
    tool_round: int,
    tool_results: Any,
) -> str:
    """Compute a deterministic SHA-256 cache key covering all inputs required by the spec."""
    payload = {
        "file_content_sha256": hashlib.sha256(file_content.encode("utf-8")).hexdigest(),
        "prompt_version": prompt_version,
        "model": model,
        "tool_round": tool_round,
        "tool_results": tool_results,
    }
    canonical = json.dumps(payload, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def extract_status_code(exc: Exception) -> Optional[int]:
    """Extract HTTP status code from a google-genai APIError or similar exception."""
    for attr in ("code", "status_code"):
        val = getattr(exc, attr, None)
        if isinstance(val, int):
            return val
        if isinstance(val, str) and val.isdigit():
            return int(val)
    msg = str(exc)
    m = re.search(r"\b(400|401|403|404|429|500|502|503|504)\b", msg)
    if m:
        return int(m.group(1))
    return None


def is_daily_quota_error(exc: Exception) -> bool:
    """Detect daily quota exhaustion (RPD / PerDay) so the run stops cleanly for next-day resume."""
    msg = str(exc).lower()
    if extract_status_code(exc) != 429:
        return False
    daily_markers = (
        "perday",
        "per_day",
        "per day",
        "requestsperday",
        "rpd",
        "daily",
    )
    return any(marker in msg for marker in daily_markers)


def is_retryable_error(exc: Exception) -> bool:
    """Retry HTTP 429 (non-daily) and 5xx only. Never retry 400."""
    code = extract_status_code(exc)
    if code == 400:
        return False
    if code == 429:
        return not is_daily_quota_error(exc)
    if code is not None and 500 <= code <= 599:
        return True
    return False


def _sanitize_error(exc: Exception) -> str:
    """Keep error strings concise and ensure any API key value is never logged."""
    msg = f"{type(exc).__name__}: {exc}".replace("\n", " ")[:400]
    api_key = os.getenv("GEMINI_API_KEY", "")
    if api_key and api_key in msg:
        msg = msg.replace(api_key, "[REDACTED]")
    return msg


@dataclass
class LLMCallResult:
    """Normalized result returned from a single generate_content round."""

    text: Optional[str]
    function_calls: list[dict[str, Any]]
    content_dump: Optional[dict[str, Any]]
    input_tokens: int
    output_tokens: int  # includes thinking_tokens per validation_rules.md section 5
    thinking_tokens: int
    latency_ms: int
    cache_hit: bool
    cost_usd: float
    cost_egp: float
    model: str
    raw_content: Any = field(default=None, repr=False)


class GeminiClient:
    """Controlled Gemini wrapper: manual retries, RPM throttle, disk cache, budget, JSONL logs."""

    def __init__(
        self,
        config_path: Optional[Path] = None,
        *,
        config: Optional[dict[str, Any]] = None,
        base_dir: Optional[Path] = None,
        call_fn: Optional[Callable[[list[Any], Any], Any]] = None,
        sleep_fn: Callable[[float], None] = time.sleep,
        clock_fn: Callable[[], float] = time.monotonic,
        request_budget_start: int = 0,
    ) -> None:
        self.config_path = config_path or DEFAULT_CONFIG_PATH
        self.base_dir = Path(base_dir) if base_dir is not None else self.config_path.parent
        self.config = config if config is not None else load_config(self.config_path)

        self.model: str = self.config["model"]
        self.timeout_seconds: int = int(self.config["timeout_seconds"])
        self.rpm_limit: int = int(self.config["rpm_limit"])
        self.min_interval: float = 60.0 / self.rpm_limit if self.rpm_limit > 0 else 0.0

        retry_cfg = self.config["retry"]
        self.max_attempts: int = int(retry_cfg["max_attempts"])
        self.backoff_seconds: list[float] = [float(x) for x in retry_cfg["backoff_seconds"]]

        self.max_total_requests: int = int(self.config["max_total_requests"])
        self.requests_made: int = request_budget_start

        pricing = self.config["pricing"]
        self.input_price_per_1m: float = float(pricing["input_per_1m_usd"])
        self.output_price_per_1m: float = float(pricing["output_per_1m_usd"])
        self.exchange_rate: float = float(self.config["exchange_rate_egp_per_usd"])
        self.tz_name: str = self.config.get("timezone", "Africa/Cairo")

        paths = self.config["paths"]
        self.cache_dir = self.base_dir / paths["cache_dir"]
        self.log_file = self.base_dir / paths["log_file"]
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.log_file.parent.mkdir(parents=True, exist_ok=True)

        self._sleep = sleep_fn
        self._clock = clock_fn
        self._last_request_ts: Optional[float] = None
        self._call_fn = call_fn
        self._sdk_client: Any = None

    def _get_sdk_client(self) -> Any:
        if self._sdk_client is not None:
            return self._sdk_client
        load_dotenv(self.base_dir / ".env")
        api_key = os.getenv("GEMINI_API_KEY")
        if not api_key:
            raise RuntimeError("GEMINI_API_KEY not found in environment or .env file.")
        from google import genai
        from google.genai import types

        # Disable SDK's own retries so every HTTP attempt is controlled and counted here.
        self._sdk_client = genai.Client(
            api_key=api_key,
            http_options=types.HttpOptions(
                timeout=self.timeout_seconds * 1000,
                retry_options=types.HttpRetryOptions(attempts=1),
            ),
        )
        return self._sdk_client

    def _estimate_cost(self, input_tokens: int, output_tokens: int) -> tuple[float, float]:
        cost_usd = (
            input_tokens * self.input_price_per_1m / 1_000_000.0
            + output_tokens * self.output_price_per_1m / 1_000_000.0
        )
        cost_egp = cost_usd * self.exchange_rate
        return round(cost_usd, 8), round(cost_egp, 6)

    def _append_log(
        self,
        *,
        registration_id: str,
        step: str,
        input_tokens: int,
        output_tokens: int,
        thinking_tokens: int,
        latency_ms: int,
        attempt: int,
        status: str,
        cache_hit: bool,
        cost_usd: float,
        cost_egp: float,
        error: Optional[str] = None,
    ) -> None:
        now = datetime.now(ZoneInfo(self.tz_name)).isoformat(timespec="seconds")
        entry: dict[str, Any] = {
            "time": now,
            "registration_id": registration_id,
            "step": step,
            "model": self.model,
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "thinking_tokens": thinking_tokens,
            "latency_ms": latency_ms,
            "attempt": attempt,
            "status": status,
            "cache_hit": cache_hit,
            "est_cost_usd": cost_usd,
            "est_cost_egp": cost_egp,
        }
        if error:
            entry["error"] = error
        with self.log_file.open("a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")

    def _throttle(self) -> None:
        if self.min_interval <= 0 or self._last_request_ts is None:
            return
        elapsed = self._clock() - self._last_request_ts
        remaining = self.min_interval - elapsed
        if remaining > 0:
            self._sleep(remaining)

    def _read_cache(self, cache_key: str) -> Optional[dict[str, Any]]:
        path = self.cache_dir / f"{cache_key}.json"
        if not path.exists():
            return None
        with path.open(encoding="utf-8") as f:
            return json.load(f)

    def _write_cache(self, cache_key: str, data: dict[str, Any]) -> None:
        path = self.cache_dir / f"{cache_key}.json"
        with path.open("w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)

    def _deserialize_content(self, content_dump: Optional[dict[str, Any]]) -> Any:
        if content_dump is None:
            return None
        try:
            from google.genai import types

            return types.Content.model_validate(content_dump)
        except Exception:
            return content_dump

    def _parse_sdk_response(self, response: Any) -> dict[str, Any]:
        usage = getattr(response, "usage_metadata", None)
        input_tokens = int(getattr(usage, "prompt_token_count", 0) or 0)
        candidates_tokens = int(getattr(usage, "candidates_token_count", 0) or 0)
        thinking_tokens = int(getattr(usage, "thoughts_token_count", 0) or 0)
        output_tokens = candidates_tokens + thinking_tokens

        text_parts: list[str] = []
        function_calls: list[dict[str, Any]] = []
        raw_content = None
        content_dump: Optional[dict[str, Any]] = None

        candidates = getattr(response, "candidates", None) or []
        if candidates:
            raw_content = getattr(candidates[0], "content", None)
            if raw_content is not None:
                if hasattr(raw_content, "model_dump"):
                    content_dump = raw_content.model_dump(mode="json", exclude_none=True)
                elif isinstance(raw_content, dict):
                    content_dump = raw_content
                parts = getattr(raw_content, "parts", None) or []
                for part in parts:
                    part_text = getattr(part, "text", None) if not isinstance(part, dict) else part.get("text")
                    if part_text is not None:
                        text_parts.append(part_text)
                    fc = getattr(part, "function_call", None) if not isinstance(part, dict) else part.get("function_call")
                    if fc is not None:
                        args = dict(getattr(fc, "args", None) or {})
                        function_calls.append(
                            {
                                "name": getattr(fc, "name", ""),
                                "args": args,
                            }
                        )

        text: Optional[str] = "".join(text_parts) if text_parts else None
        if text is None and not function_calls:
            try:
                text = response.text
            except Exception:
                text = None

        return {
            "text": text,
            "function_calls": function_calls,
            "content_dump": content_dump,
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "thinking_tokens": thinking_tokens,
        }

    def generate(
        self,
        *,
        registration_id: str,
        step: str,
        file_content: str,
        prompt_version: str,
        tool_round: int,
        tool_results: Any,
        contents: list[Any],
        config: Any,
    ) -> LLMCallResult:
        """Execute one controlled Gemini request with caching, throttling, retries, and logging."""
        cache_key = compute_cache_key(
            file_content=file_content,
            prompt_version=prompt_version,
            model=self.model,
            tool_round=tool_round,
            tool_results=tool_results,
        )

        cached = self._read_cache(cache_key)
        if cached is not None:
            self._append_log(
                registration_id=registration_id,
                step=step,
                input_tokens=int(cached["input_tokens"]),
                output_tokens=int(cached["output_tokens"]),
                thinking_tokens=int(cached.get("thinking_tokens", 0)),
                latency_ms=0,
                attempt=0,
                status="cache_hit",
                cache_hit=True,
                cost_usd=0.0,
                cost_egp=0.0,
            )
            return LLMCallResult(
                text=cached.get("text"),
                function_calls=cached.get("function_calls", []),
                content_dump=cached.get("content_dump"),
                input_tokens=int(cached["input_tokens"]),
                output_tokens=int(cached["output_tokens"]),
                thinking_tokens=int(cached.get("thinking_tokens", 0)),
                latency_ms=0,
                cache_hit=True,
                cost_usd=0.0,
                cost_egp=0.0,
                model=self.model,
                raw_content=self._deserialize_content(cached.get("content_dump")),
            )

        last_error: Optional[Exception] = None
        for attempt in range(1, self.max_attempts + 1):
            if self.requests_made >= self.max_total_requests:
                raise RequestBudgetExceededError(
                    f"Request budget reached ({self.requests_made}/{self.max_total_requests}). Stopping cleanly."
                )

            self._throttle()
            start = self._clock()
            self._last_request_ts = start
            self.requests_made += 1

            try:
                if self._call_fn is not None:
                    response = self._call_fn(contents, config)
                else:
                    client = self._get_sdk_client()
                    response = client.models.generate_content(
                        model=self.model,
                        contents=contents,
                        config=config,
                    )
                latency_ms = int((self._clock() - start) * 1000)
                parsed = self._parse_sdk_response(response)
                cost_usd, cost_egp = self._estimate_cost(
                    parsed["input_tokens"], parsed["output_tokens"]
                )

                self._write_cache(cache_key, parsed)
                self._append_log(
                    registration_id=registration_id,
                    step=step,
                    input_tokens=parsed["input_tokens"],
                    output_tokens=parsed["output_tokens"],
                    thinking_tokens=parsed["thinking_tokens"],
                    latency_ms=latency_ms,
                    attempt=attempt,
                    status="ok",
                    cache_hit=False,
                    cost_usd=cost_usd,
                    cost_egp=cost_egp,
                )
                return LLMCallResult(
                    text=parsed["text"],
                    function_calls=parsed["function_calls"],
                    content_dump=parsed["content_dump"],
                    input_tokens=parsed["input_tokens"],
                    output_tokens=parsed["output_tokens"],
                    thinking_tokens=parsed["thinking_tokens"],
                    latency_ms=latency_ms,
                    cache_hit=False,
                    cost_usd=cost_usd,
                    cost_egp=cost_egp,
                    model=self.model,
                    raw_content=self._deserialize_content(parsed["content_dump"]),
                )
            except Exception as exc:
                latency_ms = int((self._clock() - start) * 1000)
                code = extract_status_code(exc)
                status = f"error_{code}" if code is not None else "error"
                self._append_log(
                    registration_id=registration_id,
                    step=step,
                    input_tokens=0,
                    output_tokens=0,
                    thinking_tokens=0,
                    latency_ms=latency_ms,
                    attempt=attempt,
                    status=status,
                    cache_hit=False,
                    cost_usd=0.0,
                    cost_egp=0.0,
                    error=_sanitize_error(exc),
                )
                last_error = exc

                if is_daily_quota_error(exc):
                    raise DailyQuotaExhaustedError(
                        f"Daily Gemini quota exhausted on {registration_id} ({step})."
                    ) from exc

                if not is_retryable_error(exc):
                    raise NonRetryableAPIError(
                        f"Non-retryable API error ({status}) on {registration_id}: {_sanitize_error(exc)}"
                    ) from exc

                if attempt < self.max_attempts:
                    delay_idx = min(attempt - 1, len(self.backoff_seconds) - 1)
                    self._sleep(self.backoff_seconds[delay_idx])

        assert last_error is not None
        raise RuntimeError(
            f"Exhausted {self.max_attempts} attempts for {registration_id} ({step}): {_sanitize_error(last_error)}"
        ) from last_error
