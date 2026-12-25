"""CLI entry point for the Qamh Foods supplier validation service."""

from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path
from typing import Any, Optional

from src.decide import decide_registration, write_decision_record, write_error_record
from src.llm_client import (
    DailyQuotaExhaustedError,
    GeminiClient,
    RequestBudgetExceededError,
    load_config,
)
from src.lookup_tool import VendorMaster, build_lookup_function_declaration
from src.schema import SupplierExtraction

DEFAULT_CONFIG_PATH = Path(__file__).resolve().parent.parent / "config.json"


def _format_match(match: dict[str, str]) -> str:
    if "vendor_id" in match:
        return f"{match['rule']}:{match['vendor_id']}"
    if "registration_id" in match:
        return f"{match['rule']}:{match['registration_id']}"
    return str(match)


def _strip_json_fences(text: str) -> str:
    stripped = text.strip()
    if stripped.startswith("```"):
        lines = stripped.splitlines()
        if lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        return "\n".join(lines).strip()
    return stripped


def extract_with_tools(
    *,
    client: GeminiClient,
    vendor_master: VendorMaster,
    registration_id: str,
    file_content: str,
    prompt_text: str,
    prompt_version: str,
    max_tool_rounds: int,
) -> tuple[SupplierExtraction, dict[str, Any]]:
    """Run controlled tool loop (at most max_tool_rounds + 1 final answer) returning extraction and metrics."""
    from google.genai import types

    lookup_tool = types.Tool(function_declarations=[build_lookup_function_declaration()])
    base_config = types.GenerateContentConfig(
        system_instruction=prompt_text,
        tools=[lookup_tool],
        automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
        response_mime_type="application/json",
        response_schema=SupplierExtraction,
        temperature=0.0,
    )
    final_only_config = types.GenerateContentConfig(
        system_instruction=prompt_text,
        response_mime_type="application/json",
        response_schema=SupplierExtraction,
        temperature=0.0,
    )

    user_message = (
        f"Registration ID: {registration_id}\n"
        f"<registration>\n{file_content}\n</registration>"
    )
    contents: list[Any] = [types.Content(role="user", parts=[types.Part.from_text(text=user_message)])]
    accumulated_tool_results: list[dict[str, Any]] = []

    metrics: dict[str, Any] = {
        "requests": 0,
        "cache_hits": 0,
        "input_tokens": 0,
        "output_tokens": 0,
        "thinking_tokens": 0,
        "est_cost_usd": 0.0,
        "est_cost_egp": 0.0,
    }

    last_text: Optional[str] = None
    for round_idx in range(max_tool_rounds + 1):
        is_final_forced = round_idx == max_tool_rounds
        step_name = f"round_{round_idx}" if not is_final_forced else f"round_{round_idx}_final"
        req_config = final_only_config if is_final_forced else base_config

        before_requests = client.requests_made
        res = client.generate(
            registration_id=registration_id,
            step=step_name,
            file_content=file_content,
            prompt_version=prompt_version,
            tool_round=round_idx,
            tool_results=accumulated_tool_results,
            contents=contents,
            config=req_config,
        )
        metrics["requests"] += client.requests_made - before_requests
        if res.cache_hit:
            metrics["cache_hits"] += 1
        else:
            metrics["input_tokens"] += res.input_tokens
            metrics["output_tokens"] += res.output_tokens
            metrics["thinking_tokens"] += res.thinking_tokens
            metrics["est_cost_usd"] += res.cost_usd
            metrics["est_cost_egp"] += res.cost_egp

        last_text = res.text

        if not res.function_calls or is_final_forced:
            if not last_text:
                raise ValueError(f"Model returned no JSON text for {registration_id} at {step_name}.")
            extraction = SupplierExtraction.model_validate_json(_strip_json_fences(last_text))
            return extraction, metrics

        # Preserve model's earlier content unchanged so Gemini 3 thought signatures stay intact.
        if res.raw_content is not None:
            contents.append(res.raw_content)

        response_parts: list[Any] = []
        round_results: list[dict[str, Any]] = []
        for call in res.function_calls:
            fn_name = call.get("name", "")
            args = call.get("args", {}) or {}
            if fn_name == "lookup_vendor":
                tool_output = vendor_master.lookup(
                    tax_id=args.get("tax_id"),
                    iban=args.get("iban"),
                    name=args.get("name"),
                )
            else:
                tool_output = {"error": f"Unknown tool: {fn_name}"}
            round_results.append({"name": fn_name, "args": args, "result": tool_output})
            response_parts.append(
                types.Part.from_function_response(
                    name=fn_name,
                    response={"matches": tool_output} if isinstance(tool_output, list) else tool_output,
                )
            )
        accumulated_tool_results.extend(round_results)
        contents.append(types.Content(role="user", parts=response_parts))

    raise ValueError(f"Failed to obtain final JSON for {registration_id} within {max_tool_rounds + 1} rounds.")


def write_summary_csv(rows: list[dict[str, Any]], csv_path: Path) -> None:
    csv_path.parent.mkdir(parents=True, exist_ok=True)
    fieldnames = [
        "registration_id",
        "source_file",
        "decision",
        "reasons",
        "warnings",
        "matches",
        "requests",
        "input_tokens",
        "output_tokens",
        "est_cost_usd",
        "est_cost_egp",
    ]
    with csv_path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        for row in rows:
            writer.writerow(row)


def run_cli(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Qamh Foods supplier validation CLI service")
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG_PATH, help="Path to config.json")
    parser.add_argument("--only", type=str, default=None, help="Comma-separated registration IDs (e.g. REG-001,REG-003,REG-008)")
    parser.add_argument("--prompt-version", type=str, default=None, help="Override prompt_version from config.json")
    args = parser.parse_args(argv)

    config_path = args.config.resolve()
    base_dir = config_path.parent
    cfg = load_config(config_path)

    prompt_version: str = args.prompt_version or cfg["prompt_version"]
    prompt_path = base_dir / cfg["paths"]["prompts_dir"] / f"{prompt_version}.txt"
    if not prompt_path.exists():
        print(f"ERROR: Prompt file not found: {prompt_path}", file=sys.stderr)
        return 1
    prompt_text = prompt_path.read_text(encoding="utf-8")

    regs_dir = base_dir / cfg["paths"]["registrations_dir"]
    out_dir = base_dir / cfg["paths"]["out_dir"]
    summary_csv = base_dir / cfg["paths"]["run_summary_csv"]
    vendor_master_csv = base_dir / cfg["paths"]["vendor_master_csv"]
    max_tool_rounds = int(cfg["max_tool_rounds"])
    tz_name = cfg.get("timezone", "Africa/Cairo")

    files = sorted(
        [p for p in regs_dir.iterdir() if p.is_file() and p.suffix.lower() in {".txt", ".json"}],
        key=lambda p: p.name,
    )
    if args.only:
        allow = {item.strip() for item in args.only.split(",") if item.strip()}
        files = [p for p in files if p.stem in allow]

    if not files:
        print("No matching registration files found.", file=sys.stderr)
        return 1

    vendor_master = VendorMaster(vendor_master_csv)
    client = GeminiClient(config_path=config_path, config=cfg, base_dir=base_dir)

    approved_by_tax_id: dict[str, list[str]] = {}
    summary_rows: list[dict[str, Any]] = []

    total_requests = 0
    total_cache_hits = 0
    total_input_tokens = 0
    total_output_tokens = 0
    total_thinking_tokens = 0
    total_cost_usd = 0.0
    total_cost_egp = 0.0
    counts = {"approved": 0, "rejected": 0, "error": 0}
    exit_code = 0

    print(f"Running {len(files)} registration(s) | model={cfg['model']} | prompt={prompt_version}")
    for path in files:
        reg_id = path.stem
        source_file = path.name
        file_content = path.read_text(encoding="utf-8")
        before_req = client.requests_made

        try:
            extraction, metrics = extract_with_tools(
                client=client,
                vendor_master=vendor_master,
                registration_id=reg_id,
                file_content=file_content,
                prompt_text=prompt_text,
                prompt_version=prompt_version,
                max_tool_rounds=max_tool_rounds,
            )
            record = decide_registration(
                registration_id=reg_id,
                source_file=source_file,
                extraction=extraction,
                prompt_version=prompt_version,
                model=cfg["model"],
                vendor_master=vendor_master,
                approved_by_tax_id=approved_by_tax_id,
                timezone_name=tz_name,
            )
            write_decision_record(record, out_dir)

            if record["decision"] == "approved":
                tid = record["supplier"].get("tax_id")
                if tid:
                    approved_by_tax_id.setdefault(tid, []).append(reg_id)

            counts[record["decision"]] += 1
            total_requests += metrics["requests"]
            total_cache_hits += metrics["cache_hits"]
            total_input_tokens += metrics["input_tokens"]
            total_output_tokens += metrics["output_tokens"]
            total_thinking_tokens += metrics["thinking_tokens"]
            total_cost_usd += metrics["est_cost_usd"]
            total_cost_egp += metrics["est_cost_egp"]

            summary_rows.append(
                {
                    "registration_id": reg_id,
                    "source_file": source_file,
                    "decision": record["decision"],
                    "reasons": "|".join(record["reasons"]),
                    "warnings": "|".join(record["warnings"]),
                    "matches": "|".join(_format_match(m) for m in record["matches"]),
                    "requests": metrics["requests"],
                    "input_tokens": metrics["input_tokens"],
                    "output_tokens": metrics["output_tokens"],
                    "est_cost_usd": f"{metrics['est_cost_usd']:.8f}",
                    "est_cost_egp": f"{metrics['est_cost_egp']:.6f}",
                }
            )
            print(
                f"  {reg_id}: {record['decision']} | reasons={record['reasons']} "
                f"| warnings={record['warnings']} | matches={[_format_match(m) for m in record['matches']]} "
                f"| req={metrics['requests']} (cache={metrics['cache_hits']})"
            )

        except (DailyQuotaExhaustedError, RequestBudgetExceededError) as stop_exc:
            # Open Decision 6: stop instead of skipping ahead so R10 stays consistent on resume.
            print(f"\nSTOPPING RUN CLEANLY at {reg_id}: {stop_exc}", file=sys.stderr)
            print("Re-run the same command later to replay from cache and resume safely.", file=sys.stderr)
            total_requests += client.requests_made - before_req
            exit_code = 2
            break

        except Exception as exc:
            req_used = client.requests_made - before_req
            total_requests += req_used
            counts["error"] += 1
            err_msg = f"{type(exc).__name__}: {exc}"
            write_error_record(
                registration_id=reg_id,
                source_file=source_file,
                error_message=err_msg,
                prompt_version=prompt_version,
                model=cfg["model"],
                out_dir=out_dir,
                timezone_name=tz_name,
            )
            summary_rows.append(
                {
                    "registration_id": reg_id,
                    "source_file": source_file,
                    "decision": "error",
                    "reasons": "EXTRACTION_ERROR",
                    "warnings": "",
                    "matches": "",
                    "requests": req_used,
                    "input_tokens": 0,
                    "output_tokens": 0,
                    "est_cost_usd": "0.00000000",
                    "est_cost_egp": "0.000000",
                }
            )
            print(f"  {reg_id}: ERROR | {err_msg}", file=sys.stderr)

    write_summary_csv(summary_rows, summary_csv)

    print("\n--- Run Totals ---")
    print(f"Processed: {len(summary_rows)} | approved={counts['approved']} rejected={counts['rejected']} error={counts['error']}")
    print(f"Live API requests: {total_requests} (budget cap: {cfg['max_total_requests']}) | Cache hits: {total_cache_hits}")
    print(f"Tokens (live): input={total_input_tokens} output={total_output_tokens} (incl. thinking={total_thinking_tokens})")
    print(f"Estimated paid-tier cost: ${total_cost_usd:.6f} USD / {total_cost_egp:.4f} EGP")
    return exit_code


if __name__ == "__main__":
    raise SystemExit(run_cli())
