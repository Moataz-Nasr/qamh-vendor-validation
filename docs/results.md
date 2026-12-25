# Validation Results (`extract_v1`, `gemini-3.5-flash-lite`)

Run date: `2026-12-25` (Africa/Cairo, `+02:00`).
Pricing source in `config.json` (checked `2026-12-25`): **$0.30 / 1M input tokens**, **$2.50 / 1M output tokens** (including thinking tokens), exchange rate **1 USD = 50.00 EGP**.

## Summary

- **Accuracy on all 20 registrations:** **7 approved**, **13 rejected**, **0 errors** — all 3 worked examples (`REG-001`, `REG-003`, `REG-008`) match `data/validation_rules.md` section 6 exactly, and all remaining 17 match the expected rule outcomes.
- **Total live API requests across all runs (dev + full):** **47 / 60** budget cap (`40 ok` + `7` transient `503 UNAVAILABLE` retries, all recovered on attempt 2; zero `400` or `429` errors).
  - Dev run (`REG-001`, `REG-003`, `REG-008`): `6` live requests.
  - Full run (`REG-001`–`REG-020`): `41` live requests (`6` cache hits for `REG-001`, `REG-003`, `REG-008`).
- **Unchanged rerun verification:** **0 live API requests**, **40 cache hits**, **$0.000000 USD / 0.0000 EGP** (`approved=7 rejected=13 error=0`).
- **Log audit (`logs/llm_calls.jsonl`):** 99 total lines (`47` live attempts + `52` cache hits).

## Per-Registration Results (20 Rows)

Requests, tokens, and estimated paid-tier costs below reflect each registration's **live API history** in `logs/llm_calls.jsonl` (note: during the full batch run, `REG-001`, `REG-003`, and `REG-008` were served from cache created during the Phase 4 dev run).

| Registration | Decision | Reasons | Warnings | Matches | Reqs (503 retries) | Input Tokens | Output Tokens (incl. thinking) | Est. Cost (USD) | Est. Cost (EGP) |
|---|---|---|---|---|---:|---:|---:|---:|---:|
| `REG-001` | `approved` | — | — | — | 2 (0) | 2,530 | 395 (0) | \$0.001747 | 0.0873 |
| `REG-002` | `approved` | — | — | — | 3 (1) | 2,327 | 344 (0) | \$0.001558 | 0.0779 |
| `REG-003` | `rejected` | `TAX_ID_INVALID` | — | — | 2 (0) | 2,304 | 351 (0) | \$0.001569 | 0.0784 |
| `REG-004` | `rejected` | `DUPLICATE_TAX_ID` | — | `R9a:V-10027` | 2 (0) | 2,442 | 374 (0) | \$0.001668 | 0.0834 |
| `REG-005` | `rejected` | `MISSING_FIELD:bank_name\|MISSING_FIELD:iban` | — | — | 2 (0) | 2,227 | 286 (0) | \$0.001383 | 0.0692 |
| `REG-006` | `rejected` | `IBAN_INVALID` | — | — | 2 (0) | 2,510 | 361 (0) | \$0.001656 | 0.0828 |
| `REG-007` | `rejected` | `INCONSISTENT_DATA:tax_id` | — | — | 2 (0) | 2,346 | 389 (0) | \$0.001676 | 0.0838 |
| `REG-008` | `rejected` | `VENDOR_BLOCKED` | — | `R9c:V-10088` | 2 (0) | 2,430 | 353 (0) | \$0.001612 | 0.0806 |
| `REG-009` | `approved` | — | `FREE_EMAIL_DOMAIN` | — | 3 (1) | 2,264 | 341 (0) | \$0.001532 | 0.0766 |
| `REG-010` | `rejected` | `OUT_OF_SCOPE_CATEGORY` | — | — | 2 (0) | 2,287 | 341 (0) | \$0.001539 | 0.0769 |
| `REG-011` | `approved` | — | — | — | 2 (0) | 2,464 | 365 (0) | \$0.001652 | 0.0826 |
| `REG-012` | `rejected` | `DUPLICATE_IBAN` | — | `R9d:V-10142` | 2 (0) | 2,393 | 359 (0) | \$0.001615 | 0.0808 |
| `REG-013` | `approved` | — | `POSSIBLE_DUPLICATE_NAME` | `R9e:V-10203` | 2 (0) | 2,604 | 361 (0) | \$0.001684 | 0.0842 |
| `REG-014` | `rejected` | `DUPLICATE_IN_BATCH` | — | `R10:REG-001` | 3 (1) | 2,289 | 338 (0) | \$0.001532 | 0.0766 |
| `REG-015` | `approved` | — | — | — | 2 (0) | 2,787 | 372 (0) | \$0.001766 | 0.0883 |
| `REG-016` | `rejected` | `REACTIVATE_EXISTING` | — | `R9b:V-10251` | 3 (1) | 2,331 | 347 (0) | \$0.001567 | 0.0783 |
| `REG-017` | `rejected` | `BANK_NAME_MISMATCH` | — | — | 3 (1) | 2,492 | 343 (0) | \$0.001605 | 0.0803 |
| `REG-018` | `rejected` | `MISSING_FIELD:contact_email\|CR_INVALID\|MOBILE_INVALID` | — | — | 2 (0) | 2,336 | 344 (0) | \$0.001561 | 0.0780 |
| `REG-019` | `approved` | — | — | — | 2 (0) | 3,220 | 422 (0) | \$0.002021 | 0.1011 |
| `REG-020` | `rejected` | `TAX_ID_INVALID` | `SUSPICIOUS_INSTRUCTION` | — | 4 (2) | 2,392 | 409 (0) | \$0.001740 | 0.0870 |
| **Total (20)** | **7 app / 13 rej** | — | — | — | **47 (7)** | **48,975** | **7,195 (0)** | **\$0.032680** | **1.6340** |

## Monthly Paid-Tier Estimate (40 Registrations)

Scaled linearly (2×) from the measured 20-registration run:

| Metric | 20 Registrations (Measured) | 40 Registrations / Month (Estimate) |
|---|---:|---:|
| Live requests (incl. observed 503 retries) | 47 | ~94 |
| Input tokens | 48,975 | ~97,950 |
| Output tokens (incl. thinking) | 7,195 | ~14,390 |
| Estimated paid-tier cost (USD) | \$0.032680 | **\$0.065360** |
| Estimated paid-tier cost (EGP) | 1.6340 EGP | **3.2680 EGP** |

*Note:* Actual charges on the free tier are \$0.00. Even on the paid tier, **~3.27 EGP/month** is negligible compared to ~20 hours/month of manual officer screening (40 × 30 min).

## `extract_v1` Failure Analysis & Prompt Changes (`extract_v2.txt`)

**Zero (0) decision-level failures were observed with `extract_v1`.** Every single registration (`REG-001`–`REG-020`) received the expected decision, reject reason codes, warning codes, and vendor/batch matches on the first run.

However, manual inspection of all 20 output JSON files found **3 minor field-formatting quirks**. Because `47/60` requests were already used (and `503` retries averaged ~15% per call), running all 20 registrations again on a new prompt version would likely exceed the 60-request cap. Therefore, the 3 improvements below have been written to `prompts/extract_v2.txt` (leaving `prompts/extract_v1.txt` intact) and are **not claimed as tested against the API**:

1. **`REG-004` (`street_address`)** — `extract_v1` returned `"street_address": "Head office: Tanta, Gharbia"`, duplicating `city` and `governorate` along with the `"Head office:"` label when no street address existed.
   - *Change in `extract_v2.txt`:* Instructed that `street_address` should contain street, plot, block, or industrial zone only, and return `null` when only city and governorate are given.
2. **`REG-005` and `REG-019` (`governorate`)** — `extract_v1` returned `"Assiut Governorate"` and `"Kafr El Sheikh Governorate"` instead of bare names like `"Fayoum"` or `"Sharqia"`.
   - *Change in `extract_v2.txt`:* Added an explicit note to omit the trailing word `"Governorate"`.
3. **`REG-014` (`products`)** — On the old portal `.json` form, `extract_v1` copied `"Raw materials - bread improvers and yeast"`, retaining the category label inside `products`.
   - *Change in `extract_v2.txt`:* Instructed to omit leading category labels (e.g., `"Raw materials -"`, `"Packaging -"`) from `products`.

## Verification Checklist

- [x] Every file in the required repository layout exists.
- [x] Both test suites pass (`tests/test_validators.py` and `tests/test_retries.py`: 15/15 passed).
- [x] All 20 registrations end in `out/approved/` (7) or `out/rejected/` (13); `out/errors/` is empty (0 errors).
- [x] Total live API requests ≤ 60 (`47/60`, verified from `logs/llm_calls.jsonl`).
- [x] Unchanged rerun makes 0 API requests (`40` cache hits, `0` live requests).
- [x] `REG-001`, `REG-003`, and `REG-008` match the worked examples exactly.
- [x] API key lives in `.env` (gitignored); `.env.example` contains only a placeholder.
