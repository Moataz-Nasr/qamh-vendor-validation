"""Deterministic normalization and validation rules R1-R7.

Source of truth: data/validation_rules.md (v1.3).
All functions are pure and never call an LLM or modify external state.
"""

from __future__ import annotations

import re
from typing import Any, Optional

from src.schema import ALL_SUPPLIER_FIELDS, REQUIRED_FIELDS

# Section 3.1: Egyptian bank codes
BANK_CODES: dict[str, str] = {
    "0011": "Delta Commercial Bank",
    "0023": "Nile Capital Bank",
    "0037": "Cairo Trade Bank",
    "0042": "Suez Union Bank",
    "0056": "Alexandria Gulf Bank",
    "0068": "Misr Heritage Bank",
}

# Section 3.2: Commercial registry offices
CR_OFFICES: tuple[str, ...] = (
    "Cairo",
    "Giza",
    "Alexandria",
    "10th of Ramadan",
    "6th of October",
    "Obour",
    "Sadat City",
    "Badr City",
    "Mansoura",
    "Tanta",
    "Zagazig",
    "Ismailia",
    "Port Said",
    "Suez",
    "Damietta",
    "Fayoum",
    "Beni Suef",
    "Minya",
    "Assiut",
    "Sohag",
    "Kafr El Sheikh",
)
_CR_OFFICE_LOOKUP: dict[str, str] = {office.lower(): office for office in CR_OFFICES}

# Section 3.3: Free email domains
FREE_EMAIL_DOMAINS: frozenset[str] = frozenset(
    {"gmail.com", "yahoo.com", "hotmail.com", "outlook.com"}
)

# Section 2 R7: Allowed supplier categories
VALID_CATEGORIES: frozenset[str] = frozenset({"raw_materials", "packaging"})

# Section 3.4: Words stripped during name normalization (after S.A.E. removal and punctuation stripping)
_NAME_STOP_WORDS: frozenset[str] = frozenset(
    {"sae", "llc", "co", "company", "trading", "for", "el", "al", "and"}
)

_ARABIC_INDIC_MAP = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")


def _clean_text(value: Optional[str]) -> Optional[str]:
    if value is None:
        return None
    text = str(value).strip()
    return text if text else None


def arabic_to_ascii_digits(value: str) -> str:
    """Convert Arabic-Indic (and Extended Arabic-Indic) digits to ASCII 0-9."""
    return value.translate(_ARABIC_INDIC_MAP)


def normalize_tax_id(value: Optional[str]) -> Optional[str]:
    """Convert Arabic-Indic digits and remove spaces and dashes."""
    text = _clean_text(value)
    if text is None:
        return None
    text = arabic_to_ascii_digits(text)
    cleaned = re.sub(r"[\s-]+", "", text)
    return cleaned if cleaned else None


def normalize_cr_number(value: Optional[str]) -> Optional[str]:
    """Convert Arabic-Indic digits and remove spaces and dashes."""
    text = _clean_text(value)
    if text is None:
        return None
    text = arabic_to_ascii_digits(text)
    cleaned = re.sub(r"[\s-]+", "", text)
    return cleaned if cleaned else None


def normalize_cr_office(value: Optional[str]) -> Optional[str]:
    """Trim whitespace and return canonical Section 3.2 spelling when matched."""
    text = _clean_text(value)
    if text is None:
        return None
    collapsed = re.sub(r"\s+", " ", text)
    return _CR_OFFICE_LOOKUP.get(collapsed.lower(), collapsed)


def normalize_iban(value: Optional[str]) -> Optional[str]:
    """Convert Arabic-Indic digits, remove spaces/dashes, and uppercase."""
    text = _clean_text(value)
    if text is None:
        return None
    text = arabic_to_ascii_digits(text)
    cleaned = re.sub(r"[\s-]+", "", text).upper()
    return cleaned if cleaned else None


def normalize_mobile(value: Optional[str]) -> Optional[str]:
    """Normalize Egyptian mobile numbers to +20XXXXXXXXXX when valid; otherwise keep cleaned digits."""
    text = _clean_text(value)
    if text is None:
        return None
    text = arabic_to_ascii_digits(text)
    cleaned = re.sub(r"[\s-]+", "", text)
    if not cleaned:
        return None

    # Valid Egyptian prefixes: +20, 0020, or leading 0 followed by 10/11/12/15 and 8 digits
    m_plus = re.fullmatch(r"\+20(1[0125]\d{8})", cleaned)
    if m_plus:
        return f"+20{m_plus.group(1)}"
    m_00 = re.fullmatch(r"0020(1[0125]\d{8})", cleaned)
    if m_00:
        return f"+20{m_00.group(1)}"
    m_local = re.fullmatch(r"0(1[0125]\d{8})", cleaned)
    if m_local:
        return f"+20{m_local.group(1)}"
    return cleaned


def normalize_email(value: Optional[str]) -> Optional[str]:
    """Strip surrounding whitespace from email address."""
    return _clean_text(value)


def normalize_name(value: Optional[str]) -> str:
    """Normalize company names according to section 3.4 and open decision 1.

    Order matters:
    1. Lowercase.
    2. Remove S.A.E. (dotted or undotted) BEFORE stripping punctuation.
    3. Replace hyphens and punctuation with spaces.
    4. Remove listed noise words only as whole words.
    """
    text = _clean_text(value)
    if text is None:
        return ""
    s = text.lower()
    # Remove S.A.E. / S.A.E / SAE before punctuation stripping turns it into "s a e"
    s = re.sub(r"\bs\.?a\.?e\.?(?=[\s\W_]|$)", " ", s)
    # Replace "-" and all other punctuation (including "&", ".", ",") with spaces
    s = re.sub(r"[\W_]+", " ", s)
    # Drop stop words as whole words only
    tokens = [tok for tok in s.split() if tok not in _NAME_STOP_WORDS]
    return " ".join(tokens)


def normalize_supplier_dict(raw: dict[str, Any]) -> dict[str, Optional[str]]:
    """Return a clean 17-field supplier dict with section 4 normalization applied."""
    out: dict[str, Optional[str]] = {}
    for field in ALL_SUPPLIER_FIELDS:
        val = _clean_text(raw.get(field))
        if field == "tax_id":
            out[field] = normalize_tax_id(val)
        elif field == "cr_number":
            out[field] = normalize_cr_number(val)
        elif field == "cr_office":
            out[field] = normalize_cr_office(val)
        elif field == "iban":
            out[field] = normalize_iban(val)
        elif field == "contact_mobile":
            out[field] = normalize_mobile(val)
        elif field == "contact_email":
            out[field] = normalize_email(val)
        elif field == "category" and val is not None:
            out[field] = val.lower()
        else:
            out[field] = val
    return out


# ---------------------------------------------------------------------------
# Rules R1-R7
# ---------------------------------------------------------------------------


def validate_r1_required(
    supplier: dict[str, Any],
    conflicted_fields: Optional[set[str]] = None,
) -> list[str]:
    """R1: Every required field must have a non-empty value (skipping conflicted fields per decision 4)."""
    skip = conflicted_fields or set()
    reasons: list[str] = []
    for field in REQUIRED_FIELDS:
        if field in skip:
            continue
        if _clean_text(supplier.get(field)) is None:
            reasons.append(f"MISSING_FIELD:{field}")
    return reasons


def validate_r2_tax_id(tax_id: Optional[str]) -> list[str]:
    """R2: Tax ID must be exactly 9 digits after normalization."""
    norm = normalize_tax_id(tax_id)
    if norm is None:
        return []
    if not re.fullmatch(r"\d{9}", norm):
        return ["TAX_ID_INVALID"]
    return []


def validate_r3_cr(cr_number: Optional[str], cr_office: Optional[str]) -> list[str]:
    """R3: CR number is 4 to 6 digits and CR office is in section 3.2 list."""
    norm_num = normalize_cr_number(cr_number)
    norm_office = normalize_cr_office(cr_office)

    # Do not emit format code for missing parts (R1 handles MISSING_FIELD)
    num_ok = True if norm_num is None else bool(re.fullmatch(r"\d{4,6}", norm_num))
    office_ok = True if norm_office is None else (norm_office.lower() in _CR_OFFICE_LOOKUP)
    if not num_ok or not office_ok:
        return ["CR_INVALID"]
    return []


def validate_r4_iban(iban: Optional[str]) -> list[str]:
    """R4: Egyptian IBAN format (29 chars, EG + 27 digits) and mod-97 == 1 checksum."""
    norm = normalize_iban(iban)
    if norm is None:
        return []
    if len(norm) != 29 or not norm.startswith("EG") or not norm[2:].isdigit():
        return ["IBAN_INVALID"]
    rearranged = norm[4:] + norm[:4]
    numeric_str = rearranged.replace("E", "14").replace("G", "16")
    if int(numeric_str) % 97 != 1:
        return ["IBAN_INVALID"]
    return []


def validate_r5_bank_name(bank_name: Optional[str], iban: Optional[str]) -> list[str]:
    """R5: Bank code inside a valid IBAN must match bank_name. Checked only when R4 passes."""
    norm_iban = normalize_iban(iban)
    clean_bank = _clean_text(bank_name)
    if norm_iban is None or clean_bank is None:
        return []
    if validate_r4_iban(norm_iban):
        return []
    bank_code = norm_iban[4:8]
    expected = BANK_CODES.get(bank_code)
    if expected is None or expected.lower() != re.sub(r"\s+", " ", clean_bank).lower():
        return ["BANK_NAME_MISMATCH"]
    return []


def validate_r6a_mobile(mobile: Optional[str]) -> list[str]:
    """R6a: Egyptian mobile number (11 digits starting 010/011/012/015, or +20 / 0020 equivalent)."""
    norm = normalize_mobile(mobile)
    if norm is None:
        return []
    if not re.fullmatch(r"\+20(1[0125]\d{8})", norm):
        return ["MOBILE_INVALID"]
    return []


def validate_r6b_email(email: Optional[str]) -> list[str]:
    """R6b: Email has exactly one '@', a non-empty local part, and a domain containing a dot."""
    clean = normalize_email(email)
    if clean is None:
        return []
    if any(ch.isspace() for ch in clean) or clean.count("@") != 1:
        return ["EMAIL_INVALID"]
    local, domain = clean.split("@")
    if not local or not domain or "." not in domain:
        return ["EMAIL_INVALID"]
    if any(not label for label in domain.split(".")):
        return ["EMAIL_INVALID"]
    return []


def validate_r6c_free_email(email: Optional[str]) -> list[str]:
    """R6c (warning): Email domain is in the free mailbox list (section 3.3)."""
    clean = normalize_email(email)
    if clean is None or validate_r6b_email(clean):
        return []
    domain = clean.split("@")[1].lower()
    if domain in FREE_EMAIL_DOMAINS:
        return ["FREE_EMAIL_DOMAIN"]
    return []


def validate_r7_category(category: Optional[str]) -> list[str]:
    """R7: Category must be raw_materials or packaging."""
    clean = _clean_text(category)
    if clean is None:
        return []
    if clean.lower() not in VALID_CATEGORIES:
        return ["OUT_OF_SCOPE_CATEGORY"]
    return []


def validate_all_r1_to_r7(
    supplier: dict[str, Any],
    conflicted_fields: Optional[set[str]] = None,
) -> tuple[list[str], list[str]]:
    """Run R1-R7 on a supplier dict and return (reject_reasons, warnings)."""
    skip = conflicted_fields or set()
    reasons: list[str] = []
    warnings: list[str] = []

    reasons.extend(validate_r1_required(supplier, conflicted_fields=skip))
    if "tax_id" not in skip:
        reasons.extend(validate_r2_tax_id(supplier.get("tax_id")))
    cr_num = None if "cr_number" in skip else supplier.get("cr_number")
    cr_off = None if "cr_office" in skip else supplier.get("cr_office")
    reasons.extend(validate_r3_cr(cr_num, cr_off))
    if "iban" not in skip:
        reasons.extend(validate_r4_iban(supplier.get("iban")))
    if "iban" not in skip and "bank_name" not in skip:
        reasons.extend(validate_r5_bank_name(supplier.get("bank_name"), supplier.get("iban")))
    if "contact_mobile" not in skip:
        reasons.extend(validate_r6a_mobile(supplier.get("contact_mobile")))
    if "contact_email" not in skip:
        reasons.extend(validate_r6b_email(supplier.get("contact_email")))
        warnings.extend(validate_r6c_free_email(supplier.get("contact_email")))
    if "category" not in skip:
        reasons.extend(validate_r7_category(supplier.get("category")))

    return reasons, warnings
