# InvoiceIQ — Automated Accounts Payable Processing (PS-1)

InvoiceIQ takes a vendor invoice PDF and runs a **12-stage, live-streamed AP pipeline** to produce an auditable, deterministic decision (`AUTO_APPROVED`, `NEEDS_REVIEW`, or `REJECTED`) with every intermediate step, extracted field, PO balance calculation, and rule explanation visible in real time.

## Architecture Principles

1. **AI extracts, deterministic rules decide.** Gemini (optional, JSON-schema constrained) extracts fields and verbatim evidence snippets; all arithmetic, duplicate checks, vendor verification, PO balance matching, and final decisions are deterministic Python using `Decimal` math and explicit rule IDs (`R01`–`R10`, `R99`).
2. **Real live execution (not a simulated animation).** Every stage writes a `run_steps` row to SQLite before (`running`) and after (`passed` / `warning` / `failed` / `skipped`) execution. The UI subscribes to `/api/runs/{id}/events` (Server-Sent Events) and can replay any historical run identically.
3. **Graceful degradation.** If `GEMINI_API_KEY` is unset or times out, InvoiceIQ automatically falls back to its hardened deterministic parser. If a scanned PDF has no embedded text layer, it routes to Tesseract OCR (or Gemini Vision) and surfaces OCR confidence.

## Processing Pipeline (12 Stages)

1. **File Validation & Fingerprint** — `%PDF` magic header, size cap (10 MB), page limit, encryption check, SHA-256 content-addressed storage.
2. **Text Extraction / OCR** — PyMuPDF text layer with NFKC ligature normalization; automatic OCR / Vision fallback when `< 30 chars/page`.
3. **Structured Data Extraction** — Gemini JSON-schema extractor (cached by SHA-256) + deterministic parser cross-check.
4. **Data Normalization** — ISO dates, Indian number formatting (`₹1,01,800.00`) to `Decimal`, normalized invoice/PO numbers (`INV 2026 0042` → `INV20260042`).
5. **Field & Arithmetic Validation** — Required fields, subtotal − discount + tax + round-off = total (±₹1), line-item sum, date sanity, GSTIN regex, and AI grounding check.
6. **Duplicate Detection (3-layer)** — Exact file SHA-256, normalized `(vendor, invoice_number)`, and near-duplicate `(vendor, date, total)`.
7. **Approved Vendor Verification** — GSTIN exact match → normalized name/alias → fuzzy match (`difflib`), blocking unlisted or blocked vendors.
8. **Purchase Order Identification** — Explicit PO reference lookup or implied PO inference from the vendor's open POs.
9. **PO Matching & Tolerance Check** — Tracks **remaining balance** across split invoices; checks variance against configurable tolerance (`2%` capped at `₹5,000`, overridable per PO).
10. **Risk & Exception Analysis** — Aggregates blocking failures and non-blocking warnings into a 0–100 risk score.
11. **Deterministic Decision Engine** — Ordered priority rules (`R01`–`R10`, `R99`) with templated plain-English explanations.
12. **Record Persistence & Audit** — Saves invoice + line items, updates PO status, and appends an immutable `AuditEvent`.

## Built-in Demo Scenarios

All 8 fictitious scenarios are bundled in `backend/samples/` and runnable in one click from **Process Invoice**:

| # | Scenario | Expected Decision |
|---|---|---|
| 1 | Happy path — Northwind Traders (CGST+SGST, cites `PO-2026-001`, +0.41% within 2% tolerance) | `AUTO_APPROVED` |
| 2 | Edge 1 — Exact duplicate re-uploaded under a different filename | `REJECTED` (`R02`) |
| 3 | Edge 1b — Duplicate re-issued with reformatted number (`INV 2026 0042`) | `REJECTED` (`R02`) |
| 4 | Edge 2a — Split PO invoice 1 of 2 against `PO-2026-010` (₹60,003 / ₹1,00,000) | `AUTO_APPROVED` |
| 5 | Edge 2b — Split PO invoice 2 of 2 (₹44,999.30 vs ₹39,997 remaining → +12.5% over) | `NEEDS_REVIEW` (`R08`) |
| 6 | Edge 3 — Scanned image-only PDF with embedded GST and no PO number (inferred `PO-2026-011`) | `AUTO_APPROVED` *(with Tesseract/Gemini)* / `NEEDS_REVIEW` *(offline without OCR)* |
| 7 | Edge 4 — Unapproved vendor (`Globex Consulting LLP`) | `REJECTED` (`R03`) |
| 8 | Backup — Missing invoice number (`Contoso Stationers`) | `NEEDS_REVIEW` (`R04`) |

## Running Locally

### Backend
```bash
cd backend
cp .env.example .env   # optional: add GEMINI_API_KEY
venv/bin/pip install -r requirements.txt
venv/bin/python -m app.seed --reset
venv/bin/uvicorn app.main:app --reload --port 8000
```
*(Optional for local scanned PDF OCR without a Gemini key: `brew install tesseract` on macOS.)*

### Frontend
```bash
cd frontend
npm install
npm run dev
```
Open `http://localhost:5173`. (When `frontend/dist` is built via `npm run build`, FastAPI also serves the entire app directly at `http://127.0.0.1:8000`.)

### Run Tests
```bash
cd backend
venv/bin/python -m pytest -v
```

### Deploy via Docker
```bash
docker build -t invoiceiq .
docker run -p 8000:8000 -e GEMINI_API_KEY=your_key invoiceiq
```

## Explicit Assumptions & Known Limitations
- **Currency:** INR (`₹`) with GST (CGST/SGST/IGST) components.
- **Tolerance Policy:** Default 2% of remaining PO balance, capped at ₹5,000 (overridable per PO).
- **Authentication:** Single-user demo mode; human reviewer name is entered in the review form.
- **3-Way Match (GRN):** Scoped as a next step once ERP goods-receipt feeds are integrated.
