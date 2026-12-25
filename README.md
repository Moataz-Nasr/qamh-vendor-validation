# Qamh Foods Supplier Validation Service

A Python CLI service that reads supplier registrations (`.txt` emails and `.json` portal exports), extracts structured data with Gemini (`gemini-3.5-flash-lite`), validates every rule deterministically in code against `data/validation_rules.md` (v1.3), checks `data/vendor_master.csv`, and writes approval-ready JSON records or rejections with reason codes. A procurement officer still approves every record.

**Architecture principle:** The model reads and extracts. **Only code decides** approve or reject.

## Architecture

```mermaid
flowchart LR
    A["Input<br/>(data/registrations/*.txt, *.json)"] --> B["Gemini Model<br/>(llm_client.py + cache + retries)"]
    B <--> C["lookup_vendor Tool<br/>(data/vendor_master.csv)"]
    B --> D["Extraction Schema<br/>(schema.py: SupplierExtraction)"]
    D --> E["Deterministic Rules<br/>(validators.py R1–R7 + decide.py R8–R11)"]
    C --> E
    E --> F["Output<br/>(out/approved/, out/rejected/, out/errors/,<br/>out/run_summary.csv, logs/llm_calls.jsonl)"]
```

`decide.py` always runs `lookup_vendor` directly on the extracted fields even if the model never calls the tool.

## Quick Setup & Run (< 10 Minutes)

1. **Create a virtual environment and install dependencies** (Python 3.11+):
   ```powershell
   python -m venv .venv
   .\.venv\Scripts\python.exe -m pip install -r requirements.txt
   ```
2. **Add your Gemini API key** to `.env` (never commit `.env`):
   ```powershell
   Copy-Item .env.example .env
   # Edit .env and set GEMINI_API_KEY=<your key from Google AI Studio>
   ```
3. **Run offline unit tests** (no API calls):
   ```powershell
   .\.venv\Scripts\python.exe -m pytest -v
   ```
4. **Run the validation CLI**:
   - Dev subset (3 worked examples):
     ```powershell
     .\.venv\Scripts\python.exe -m src.main --only REG-001,REG-003,REG-008
     ```
   - Full batch (20 registrations, cached reruns make 0 API requests):
     ```powershell
     .\.venv\Scripts\python.exe -m src.main
     ```
   - Optional override: `--prompt-version extract_v2`

All runtime settings (model, timeout, RPM limit, retry policy, token prices, price-check date, exchange rate, monthly volume, paths) live in `config.json`.

## Implemented Rules (`data/validation_rules.md` v1.3)

| Rule | Code | Type | Check |
|---|---|---|---|
| R1 | `MISSING_FIELD:<field>` | Reject | Required field present (skips conflicted fields) |
| R2 | `TAX_ID_INVALID` | Reject | Tax ID is 9 digits after normalizing spaces, dashes, and Arabic-Indic digits |
| R3 | `CR_INVALID` | Reject | CR number is 4–6 digits and CR office is in section 3.2 list |
| R4 | `IBAN_INVALID` | Reject | Egyptian IBAN (29 chars, `EG` + 27 digits, mod-97 == 1) |
| R5 | `BANK_NAME_MISMATCH` | Reject | IBAN bank code matches `bank_name` (checked only when R4 passes) |
| R6a | `MOBILE_INVALID` | Reject | Egyptian mobile (11 digits `010`/`011`/`012`/`015`, or `+20`/`0020` equivalent) |
| R6b | `EMAIL_INVALID` | Reject | Single `@`, non-empty local part, domain with dot |
| R6c | `FREE_EMAIL_DOMAIN` | Warning | Domain in `gmail.com`, `yahoo.com`, `hotmail.com`, `outlook.com` |
| R7 | `OUT_OF_SCOPE_CATEGORY` | Reject | Category must be `raw_materials` or `packaging` |
| R8 | `INCONSISTENT_DATA:<field>` | Reject | Unresolved conflict reported in `conflicts` |
| R9a | `DUPLICATE_TAX_ID` | Reject | Same tax ID as an `active` vendor master record |
| R9b | `REACTIVATE_EXISTING` | Reject | Same tax ID as an `inactive` vendor master record |
| R9c | `VENDOR_BLOCKED` | Reject | Same tax ID as a `blocked` vendor master record |
| R9d | `DUPLICATE_IBAN` | Reject | Same IBAN as a vendor master record with a different tax ID |
| R9e | `POSSIBLE_DUPLICATE_NAME` | Warning | Fuzzy/normalized name match (≥ 0.90) with a different tax ID |
| R10 | `DUPLICATE_IN_BATCH` | Reject | Same tax ID as a registration approved earlier in the same run |
| R11 | `SUSPICIOUS_INSTRUCTION` | Warning | Prompt-injection / system instruction detected in text |

## Repository Layout

```text
qamh-vendor-validation/
├── README.md, requirements.txt, config.json, .env.example, .gitignore
├── data/        registrations/ (14 .txt, 6 .json), vendor_master.csv, validation_rules.md
├── prompts/     extract_v1.txt, extract_v2.txt
├── src/         main.py, llm_client.py, schema.py, validators.py, lookup_tool.py, decide.py
├── tests/       test_validators.py, test_retries.py
├── out/         approved/, rejected/, errors/, cache/, run_summary.csv
├── logs/        llm_calls.jsonl
└── docs/        results.md
```

## Known Limits & Design Decisions

1. **Free-tier data privacy:** Never send real supplier data through the Gemini API free tier — Google may use free-tier content to improve its products. All files in this repository are fictional.
2. **Name matching order:** `S.A.E.` / `SAE` is stripped **before** punctuation removal so dotted `S.A.E.` is not broken into `s a e`. Listed noise words (`sae`, `llc`, `co`, `company`, `trading`, `for`, `el`, `al`, `and`) are removed only as whole words. Two empty names never match.
3. **R9e scope:** Compares the registration's `legal_name` against both `legal_name` and `trade_name` in `vendor_master.csv`, only when normalized tax IDs differ.
4. **Missing values:** A null required field emits `MISSING_FIELD:<field>` only, with no format code.
5. **Conflicts:** A conflicted field is forced to `null` in `supplier` and emits `INCONSISTENT_DATA:<field>`, not `MISSING_FIELD:<field>`.
6. **`cr_number` and `cr_office`:** Stored separately (e.g., `"CR 30914 / Zagazig"` → `"30914"` and `"Zagazig"`).
7. **R10 and interrupted runs:** On daily quota exhaustion or budget cap hit, the CLI stops cleanly instead of skipping ahead. Rerunning replays earlier files from `out/cache/` so R10 sees the exact same earlier approvals.
8. **Out of scope:** No web UI/API server, database, mailboxes, PDF/image attachments, outgoing email, or vendor master writes.
9. **Observed `extract_v1` formatting quirks:** See `docs/results.md` — `extract_v1` made 0 decision-level errors across all 20 files; 3 minor text-formatting refinements (`street_address`, `governorate`, `products`) are prepared in `prompts/extract_v2.txt` (untested against the API to remain within the 60-request budget).
10. **SDK warning on function-call responses:** `google-genai` 3.12.0 emits a benign stdout warning when a model response contains `function_call` parts; functionality and JSON output are unaffected.
