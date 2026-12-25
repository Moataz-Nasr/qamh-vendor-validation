"""Vendor master lookup tool and Gemini function declaration."""

from __future__ import annotations

import csv
import difflib
import json
from pathlib import Path
from typing import Any, Optional

from src.validators import normalize_iban, normalize_name, normalize_tax_id

DEFAULT_CONFIG_PATH = Path(__file__).resolve().parent.parent / "config.json"
NAME_SIMILARITY_THRESHOLD = 0.90


def _load_vendor_master_path(config_path: Optional[Path] = None) -> Path:
    cfg_path = config_path or DEFAULT_CONFIG_PATH
    with cfg_path.open(encoding="utf-8") as f:
        cfg = json.load(f)
    base = cfg_path.parent
    return base / cfg["paths"]["vendor_master_csv"]


class VendorMaster:
    """In-memory normalized index over data/vendor_master.csv."""

    def __init__(self, csv_path: Optional[Path] = None) -> None:
        self.csv_path = Path(csv_path) if csv_path is not None else _load_vendor_master_path()
        self.rows: list[dict[str, str]] = []
        self._load()

    def _load(self) -> None:
        with self.csv_path.open(encoding="utf-8", newline="") as f:
            reader = csv.DictReader(f)
            for row in reader:
                norm_tax = normalize_tax_id(row.get("tax_id")) or ""
                norm_iban = normalize_iban(row.get("iban")) or ""
                norm_legal = normalize_name(row.get("legal_name"))
                norm_trade = normalize_name(row.get("trade_name"))
                self.rows.append(
                    {
                        "vendor_id": (row.get("vendor_id") or "").strip(),
                        "legal_name": (row.get("legal_name") or "").strip(),
                        "trade_name": (row.get("trade_name") or "").strip(),
                        "status": (row.get("status") or "").strip().lower(),
                        "norm_tax_id": norm_tax,
                        "norm_iban": norm_iban,
                        "norm_legal_name": norm_legal,
                        "norm_trade_name": norm_trade,
                    }
                )

    def _names_match(self, query_norm: str, candidate_norm: str) -> bool:
        """Compare two already-normalized names (never match two empty names)."""
        if not query_norm or not candidate_norm:
            return False
        if query_norm == candidate_norm:
            return True
        return difflib.SequenceMatcher(None, query_norm, candidate_norm).ratio() >= NAME_SIMILARITY_THRESHOLD

    def lookup(
        self,
        tax_id: Optional[str] = None,
        iban: Optional[str] = None,
        name: Optional[str] = None,
    ) -> list[dict[str, Any]]:
        """Return every matching vendor with vendor_id, legal_name, status, and match_reasons."""
        q_tax = normalize_tax_id(tax_id) or ""
        q_iban = normalize_iban(iban) or ""
        q_name = normalize_name(name)

        matches: list[dict[str, Any]] = []
        for row in self.rows:
            reasons: list[str] = []
            same_tax = bool(q_tax) and bool(row["norm_tax_id"]) and q_tax == row["norm_tax_id"]
            if same_tax:
                reasons.append("tax_id")

            # R9d: same IBAN as a vendor with a DIFFERENT tax ID (any status)
            if q_iban and row["norm_iban"] and q_iban == row["norm_iban"] and not same_tax:
                reasons.append("iban")

            # R9e (decision 2): compare registration legal_name with vendor legal_name AND trade_name
            # Apply only when tax IDs differ
            if q_name and not same_tax:
                if self._names_match(q_name, row["norm_legal_name"]) or self._names_match(
                    q_name, row["norm_trade_name"]
                ):
                    reasons.append("name")

            if reasons:
                matches.append(
                    {
                        "vendor_id": row["vendor_id"],
                        "legal_name": row["legal_name"],
                        "status": row["status"],
                        "match_reasons": reasons,
                    }
                )
        return matches


_DEFAULT_MASTER: Optional[VendorMaster] = None


def get_default_vendor_master() -> VendorMaster:
    global _DEFAULT_MASTER
    if _DEFAULT_MASTER is None:
        _DEFAULT_MASTER = VendorMaster()
    return _DEFAULT_MASTER


def lookup_vendor(
    tax_id: Optional[str] = None,
    iban: Optional[str] = None,
    name: Optional[str] = None,
) -> list[dict[str, Any]]:
    """Look up matching suppliers in Qamh Foods' vendor master by tax ID, IBAN, or legal name.

    Args:
        tax_id: Supplier tax registration number (any spacing/dash/digit format).
        iban: Supplier IBAN (spaces and case ignored).
        name: Supplier full legal name.

    Returns:
        List of every matching vendor with vendor_id, legal_name, status, and match_reasons.
    """
    return get_default_vendor_master().lookup(tax_id=tax_id, iban=iban, name=name)


def build_lookup_function_declaration() -> Any:
    """Return a google.genai FunctionDeclaration for lookup_vendor."""
    from google.genai import types

    return types.FunctionDeclaration(
        name="lookup_vendor",
        description=(
            "Search Qamh Foods' vendor master CSV for existing suppliers matching the given "
            "tax ID, IBAN, or legal name. Returns every match with vendor_id, legal_name, "
            "status (active/inactive/blocked), and match_reasons."
        ),
        parameters=types.Schema(
            type=types.Type.OBJECT,
            properties={
                "tax_id": types.Schema(
                    type=types.Type.STRING,
                    description="Supplier tax registration number as extracted (nullable).",
                    nullable=True,
                ),
                "iban": types.Schema(
                    type=types.Type.STRING,
                    description="Supplier IBAN as extracted (nullable).",
                    nullable=True,
                ),
                "name": types.Schema(
                    type=types.Type.STRING,
                    description="Supplier full legal name as extracted (nullable).",
                    nullable=True,
                ),
            },
        ),
    )
