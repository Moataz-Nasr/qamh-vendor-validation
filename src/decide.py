"""Deterministic decision engine applying R1-R11 and writing section 4 JSON output."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any, Optional
from zoneinfo import ZoneInfo

from src.lookup_tool import VendorMaster, get_default_vendor_master
from src.schema import ALL_SUPPLIER_FIELDS, SupplierExtraction
from src.validators import normalize_supplier_dict, validate_all_r1_to_r7


def _dedupe(items: list[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for item in items:
        if item not in seen:
            seen.add(item)
            out.append(item)
    return out


def decide_registration(
    *,
    registration_id: str,
    source_file: str,
    extraction: SupplierExtraction,
    prompt_version: str,
    model: str,
    vendor_master: Optional[VendorMaster] = None,
    approved_by_tax_id: Optional[dict[str, list[str]]] = None,
    timezone_name: str = "Africa/Cairo",
) -> dict[str, Any]:
    """Evaluate R1-R11 deterministically and build a section 4 output record.

    Always executes lookup_vendor directly against the vendor master even if the LLM skipped
    calling the tool.
    """
    vm = vendor_master if vendor_master is not None else get_default_vendor_master()
    earlier_approved = approved_by_tax_id or {}

    reasons: list[str] = []
    warnings: list[str] = []
    matches: list[dict[str, str]] = []

    # Open Decision 4 & R8: conflicted fields are null in supplier and get INCONSISTENT_DATA:<field>
    conflicted_fields: set[str] = set()
    for conflict in extraction.conflicts:
        field_name = (conflict.field or "").strip()
        if field_name:
            conflicted_fields.add(field_name)
            reasons.append(f"INCONSISTENT_DATA:{field_name}")

    # Build raw supplier dict and force conflicted fields to None
    raw_supplier: dict[str, Optional[str]] = {
        field: getattr(extraction, field, None) for field in ALL_SUPPLIER_FIELDS
    }
    for field_name in conflicted_fields:
        if field_name in raw_supplier:
            raw_supplier[field_name] = None

    # Normalize values for output & deterministic checks (section 4)
    supplier = normalize_supplier_dict(raw_supplier)

    # R1-R7
    r1_7_reasons, r1_7_warnings = validate_all_r1_to_r7(
        supplier, conflicted_fields=conflicted_fields
    )
    reasons.extend(r1_7_reasons)
    warnings.extend(r1_7_warnings)

    # R9: ALWAYS run vendor master lookup directly in code (non-negotiable rule 4)
    vm_hits = vm.lookup(
        tax_id=supplier.get("tax_id"),
        iban=supplier.get("iban"),
        name=supplier.get("legal_name"),
    )
    for hit in vm_hits:
        vendor_id = hit["vendor_id"]
        status = hit["status"]
        hit_reasons = hit.get("match_reasons", [])

        if "tax_id" in hit_reasons:
            if status == "active":
                reasons.append("DUPLICATE_TAX_ID")
                matches.append({"rule": "R9a", "vendor_id": vendor_id, "status": status})
            elif status == "inactive":
                reasons.append("REACTIVATE_EXISTING")
                matches.append({"rule": "R9b", "vendor_id": vendor_id, "status": status})
            elif status == "blocked":
                reasons.append("VENDOR_BLOCKED")
                matches.append({"rule": "R9c", "vendor_id": vendor_id, "status": status})
        else:
            if "iban" in hit_reasons:
                reasons.append("DUPLICATE_IBAN")
                matches.append({"rule": "R9d", "vendor_id": vendor_id, "status": status})
            if "name" in hit_reasons:
                warnings.append("POSSIBLE_DUPLICATE_NAME")
                matches.append({"rule": "R9e", "vendor_id": vendor_id, "status": status})

    # R10: Same tax ID as a registration approved earlier in the same run
    tax_id = supplier.get("tax_id")
    if tax_id and tax_id in earlier_approved:
        reasons.append("DUPLICATE_IN_BATCH")
        for earlier_id in earlier_approved[tax_id]:
            matches.append({"rule": "R10", "registration_id": earlier_id})

    # R11: Suspicious instructions found in registration text
    if any((s or "").strip() for s in extraction.suspicious_instructions):
        warnings.append("SUSPICIOUS_INSTRUCTION")

    reasons = _dedupe(reasons)
    warnings = _dedupe(warnings)
    decision = "rejected" if reasons else "approved"
    processed_at = datetime.now(ZoneInfo(timezone_name)).isoformat(timespec="seconds")

    return {
        "registration_id": registration_id,
        "source_file": source_file,
        "decision": decision,
        "reasons": reasons,
        "warnings": warnings,
        "matches": matches,
        "supplier": supplier,
        "prompt_version": prompt_version,
        "model": model,
        "processed_at": processed_at,
    }


def write_decision_record(record: dict[str, Any], out_dir: Path) -> Path:
    """Write record to out/approved/ or out/rejected/ and remove any stale copy elsewhere."""
    reg_id = record["registration_id"]
    decision = record["decision"]
    approved_path = out_dir / "approved" / f"{reg_id}.json"
    rejected_path = out_dir / "rejected" / f"{reg_id}.json"
    error_path = out_dir / "errors" / f"{reg_id}.json"

    approved_path.parent.mkdir(parents=True, exist_ok=True)
    rejected_path.parent.mkdir(parents=True, exist_ok=True)

    target = approved_path if decision == "approved" else rejected_path
    for stale in (approved_path, rejected_path, error_path):
        if stale != target and stale.exists():
            stale.unlink()

    with target.open("w", encoding="utf-8") as f:
        json.dump(record, f, ensure_ascii=False, indent=2)
    return target


def write_error_record(
    *,
    registration_id: str,
    source_file: str,
    error_message: str,
    prompt_version: str,
    model: str,
    out_dir: Path,
    timezone_name: str = "Africa/Cairo",
) -> Path:
    """Write an error JSON record to out/errors/ when a registration fails unrecoverably."""
    approved_path = out_dir / "approved" / f"{registration_id}.json"
    rejected_path = out_dir / "rejected" / f"{registration_id}.json"
    error_path = out_dir / "errors" / f"{registration_id}.json"
    error_path.parent.mkdir(parents=True, exist_ok=True)
    for stale in (approved_path, rejected_path):
        if stale.exists():
            stale.unlink()

    payload = {
        "registration_id": registration_id,
        "source_file": source_file,
        "decision": "error",
        "error": error_message,
        "prompt_version": prompt_version,
        "model": model,
        "processed_at": datetime.now(ZoneInfo(timezone_name)).isoformat(timespec="seconds"),
    }
    with error_path.open("w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
    return error_path
