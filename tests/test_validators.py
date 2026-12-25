"""Offline unit tests for validators, normalization, lookup_vendor, and REG-002 JSON parsing."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from src.lookup_tool import VendorMaster
from src.validators import (
    normalize_cr_number,
    normalize_cr_office,
    normalize_iban,
    normalize_mobile,
    normalize_name,
    normalize_supplier_dict,
    normalize_tax_id,
    validate_all_r1_to_r7,
    validate_r1_required,
    validate_r2_tax_id,
    validate_r3_cr,
    validate_r4_iban,
    validate_r5_bank_name,
    validate_r6a_mobile,
    validate_r6b_email,
    validate_r6c_free_email,
    validate_r7_category,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
VENDOR_MASTER_CSV = REPO_ROOT / "data" / "vendor_master.csv"
REG_002_JSON = REPO_ROOT / "data" / "registrations" / "REG-002.json"


def test_iban_section_3_1_examples() -> None:
    # Valid example from validation_rules.md section 3.1
    assert validate_r4_iban("EG81 0011 5306 2601 8159 0830 1661 3") == []
    # Same account with wrong check digits (invalid)
    assert validate_r4_iban("EG90 0011 5306 2601 8159 0830 1661 3") == ["IBAN_INVALID"]
    # Wrong length / prefix
    assert validate_r4_iban("EG8100115306") == ["IBAN_INVALID"]
    assert validate_r4_iban("DE89370400440532013000") == ["IBAN_INVALID"]
    # Null handled by R1, not R4
    assert validate_r4_iban(None) == []


def test_bank_name_r5_only_when_r4_passes() -> None:
    # Matching bank code 0011 -> Delta Commercial Bank
    assert validate_r5_bank_name("Delta Commercial Bank", "EG81 0011 5306 2601 8159 0830 1661 3") == []
    # Wrong bank name for valid IBAN (0011 vs Cairo Trade Bank)
    assert validate_r5_bank_name("Cairo Trade Bank", "EG81 0011 5306 2601 8159 0830 1661 3") == [
        "BANK_NAME_MISMATCH"
    ]
    # Invalid IBAN -> R5 MUST be skipped
    assert validate_r5_bank_name("Cairo Trade Bank", "EG90 0011 5306 2601 8159 0830 1661 3") == []


def test_tax_id_normalization_and_r2() -> None:
    assert normalize_tax_id("318-402-557") == "318402557"
    assert normalize_tax_id("٣٤٧-٢١٥-٦٨٩") == "347215689"
    assert validate_r2_tax_id("٣٤٧-٢١٥-٦٨٩") == []
    assert validate_r2_tax_id("417 362 08") == ["TAX_ID_INVALID"]
    assert validate_r2_tax_id("771-903-5546") == ["TAX_ID_INVALID"]
    assert validate_r2_tax_id("12345A789") == ["TAX_ID_INVALID"]
    assert validate_r2_tax_id(None) == []


def test_cr_number_and_office_r3() -> None:
    assert normalize_cr_number("48 213") == "48213"
    assert normalize_cr_office("  10th of ramadan ") == "10th of Ramadan"
    assert validate_r3_cr("48213", "10th of Ramadan") == []
    assert validate_r3_cr("4123", "Tanta") == []
    assert validate_r3_cr("45A12", "Beni Suef") == ["CR_INVALID"]
    assert validate_r3_cr("123", "Cairo") == ["CR_INVALID"]
    assert validate_r3_cr("1234567", "Cairo") == ["CR_INVALID"]
    assert validate_r3_cr("12345", "Unknown City") == ["CR_INVALID"]
    # Null required field handled by R1 only
    assert validate_r3_cr(None, "Cairo") == []
    assert validate_r3_cr("12345", None) == []


def test_mobile_normalization_and_r6a() -> None:
    assert normalize_mobile("0100 482 3391") == "+201004823391"
    assert normalize_mobile("+20 100 482 3391") == "+201004823391"
    assert normalize_mobile("0020-122-451-8830") == "+201224518830"
    assert normalize_mobile("٠١٥٥٠ ٨٧٣ ٢١٤") == "+201550873214"
    assert validate_r6a_mobile("0100 482 3391") == []
    assert validate_r6a_mobile("+20 100 482 3391") == []
    assert validate_r6a_mobile("00201112093475") == []
    assert validate_r6a_mobile("0109 552 813") == ["MOBILE_INVALID"]  # 10 digits
    assert validate_r6a_mobile("0130 123 4567") == ["MOBILE_INVALID"]  # invalid prefix 013
    assert validate_r6a_mobile("047 322 1845") == ["MOBILE_INVALID"]  # landline
    # Invalid mobile kept visible without fabricating +20
    assert normalize_mobile("0109 552 813") == "0109552813"


def test_email_r6b_and_free_domain_r6c() -> None:
    assert validate_r6b_email("m.fathy@elnour-ingredients.com") == []
    assert validate_r6b_email("missing-at.com") == ["EMAIL_INVALID"]
    assert validate_r6b_email("a@b@c.com") == ["EMAIL_INVALID"]
    assert validate_r6b_email("@domain.com") == ["EMAIL_INVALID"]
    assert validate_r6b_email("user@nodot") == ["EMAIL_INVALID"]
    assert validate_r6b_email("user@bad..domain.com") == ["EMAIL_INVALID"]

    assert validate_r6c_free_email("hassanbros.seeds@gmail.com") == ["FREE_EMAIL_DOMAIN"]
    assert validate_r6c_free_email("someone@OUTLOOK.COM") == ["FREE_EMAIL_DOMAIN"]
    assert validate_r6c_free_email("m.fathy@elnour-ingredients.com") == []
    assert validate_r6c_free_email("invalid-email@gmail") == []


def test_category_r7() -> None:
    assert validate_r7_category("raw_materials") == []
    assert validate_r7_category("packaging") == []
    assert validate_r7_category("other") == ["OUT_OF_SCOPE_CATEGORY"]
    assert validate_r7_category(None) == []


def test_r1_skips_conflicted_fields() -> None:
    supplier = {
        "legal_name": "Fayoum Dairy Ingredients",
        "tax_id": None,
        "cr_number": "40762",
        "cr_office": "Fayoum",
        "category": "raw_materials",
        "city": "Fayoum",
        "governorate": "Fayoum",
        "contact_name": "Dina Osman",
        "contact_mobile": "0150 228 9416",
        "contact_email": "dina.osman@fayoumdairy.com",
        "bank_name": "Suez Union Bank",
        "iban": None,
    }
    reasons = validate_r1_required(supplier, conflicted_fields={"tax_id"})
    assert "MISSING_FIELD:tax_id" not in reasons
    assert reasons == ["MISSING_FIELD:iban"]


def test_name_normalization_decision_1() -> None:
    assert normalize_name("Example Foods S.A.E.") == "example foods"
    assert normalize_name("Example Foods SAE") == "example foods"
    assert normalize_name("El-Amal & Sons Trading Co., LLC") == "amal sons"
    assert normalize_name("Al Amal Plastics Industries") == "amal plastics industries"
    assert normalize_name("Al-Amal Plastic Industries S.A.E.") == "amal plastic industries"
    assert normalize_name("") == ""
    assert normalize_name(None) == ""


def test_vendor_master_lookup_duplicates_and_edge_cases() -> None:
    vm = VendorMaster(VENDOR_MASTER_CSV)

    # Duplicate supplier entered twice in vendor_master.csv (V-10133 inactive & V-10290 active)
    dup_hits = vm.lookup(tax_id="180-674-124")
    ids = {h["vendor_id"]: h["status"] for h in dup_hits}
    assert ids == {"V-10133": "inactive", "V-10290": "active"}

    # REG-008 blocked vendor
    blocked_hits = vm.lookup(tax_id="157-304-826", name="Golden Seal Packaging Co.")
    assert len(blocked_hits) == 1
    assert blocked_hits[0]["vendor_id"] == "V-10088"
    assert blocked_hits[0]["status"] == "blocked"
    assert blocked_hits[0]["match_reasons"] == ["tax_id"]  # name skipped because tax_id matches

    # REG-012 IBAN collision with different tax ID (V-10142)
    iban_hits = vm.lookup(
        tax_id="238-664-105",
        iban="EG61 0037 2592 8464 1043 1257 8923 6",
        name="Nile Star Oils Trading LLC",
    )
    assert len(iban_hits) == 1
    assert iban_hits[0]["vendor_id"] == "V-10142"
    assert iban_hits[0]["match_reasons"] == ["iban"]

    # REG-013 fuzzy name match with different tax ID (V-10203)
    name_hits = vm.lookup(
        tax_id="571839246",
        iban="EG97 0011 0183 1985 9337 0809 8653 2",
        name="Al Amal Plastics Industries",
    )
    assert len(name_hits) == 1
    assert name_hits[0]["vendor_id"] == "V-10203"
    assert name_hits[0]["match_reasons"] == ["name"]

    # Empty name never matches anything
    assert vm.lookup(tax_id=None, iban=None, name="") == []


def test_reg_002_offline_json_parsing_and_validation() -> None:
    raw = json.loads(REG_002_JSON.read_text(encoding="utf-8"))
    # Parse old portal form fields into extracted shape
    cr_match = re.match(r"CR\s*(\d+)\s*/\s*(.+)", raw["cr"])
    assert cr_match is not None
    bank_parts = raw["bank_details"].split(" - ")
    bank_name = bank_parts[0].strip()
    iban_match = re.search(r"EG\d+", raw["bank_details"])
    assert iban_match is not None

    extracted = normalize_supplier_dict(
        {
            "legal_name": raw["company"],
            "trade_name": None,
            "tax_id": raw["TaxNo"],
            "cr_number": cr_match.group(1),
            "cr_office": cr_match.group(2),
            "category": "packaging",
            "products": raw["type_of_supply"],
            "street_address": None,
            "city": raw["city"],
            "governorate": raw["governorate"],
            "contact_name": raw["contact_person"],
            "contact_role": None,
            "contact_mobile": raw["mobile"],
            "contact_email": raw["email"],
            "bank_name": bank_name,
            "iban": iban_match.group(0),
            "payment_terms": None,
        }
    )

    assert extracted["cr_number"] == "30914"
    assert extracted["cr_office"] == "Zagazig"
    assert extracted["bank_name"] == "Nile Capital Bank"
    assert extracted["iban"] == "EG900023505813695040102201171"
    assert extracted["iban"][4:8] == "0023"

    reasons, warnings = validate_all_r1_to_r7(extracted)
    assert reasons == []
    assert warnings == []

    # Check against vendor master
    vm = VendorMaster(VENDOR_MASTER_CSV)
    assert vm.lookup(tax_id=extracted["tax_id"], iban=extracted["iban"], name=extracted["legal_name"]) == []
