# InvoiceIQ — Automated Accounts Payable Processing (PS-1)

InvoiceIQ is a full-stack Accounts Payable automation engine built for the **Zamp AI Solutions Analyst Case Study (PS-1)**. It accepts vendor invoice PDFs (machine-readable or scanned), runs a **12-stage live-streamed backend pipeline**, and produces an auditable, deterministic decision (`AUTO_APPROVED`, `NEEDS_REVIEW`, or `REJECTED`) with every intermediate stage, extracted field, PO balance calculation, and fired rule visible in real time.

> **Core Engineering Principle:** *AI extracts. Deterministic Python rules validate and decide. Every action is auditable.*

---

## Architecture

```mermaid
flowchart TB
  subgraph UI["React + Vite SPA (served by FastAPI in production)"]
    D["Dashboard & Analytics"]
    P["Process Invoice (Live SSE Timeline)"]
    Q["Review Queue & Invoices"]
    R["Vendors, POs & Audit Trail"]
  end

  subgraph API["FastAPI Single-Worker Service"]
    REST["REST API (/api/*)"]
    SSE["SSE Stream (/api/runs/{id}/events)"]
    ORCH["12-Stage Pipeline Orchestrator (Background Thread)"]
    LOCK["PO Concurrency Lock (PG FOR UPDATE / SQLite Lock)"]
    EXT["Gemini JSON-Schema Extractor + Deterministic Regex Fallback"]
    OCR["Tesseract OCR / Vision LLM"]
    RULES["Deterministic Rule Engine (R01–R10, R99)"]
  end

  subgraph DB["Persistence (Dual-Dialect SQLAlchemy + Alembic)"]
    PG[("Neon PostgreSQL (Production)")]
    SQ[("SQLite WAL (Local Dev Fallback)")]
  end

  P -- "POST /api/runs" --> REST
  P -- "EventSource" --> SSE
  REST --> ORCH
  ORCH --> EXT
  ORCH --> OCR
  ORCH --> RULES
  ORCH --> LOCK
  LOCK --> DB
  SSE -- "tails run_steps" --> DB
```

---

## 12-Stage Processing Workflow

1. **File Validation & Fingerprint** — `%PDF` magic header, size limit (10 MB), page limit (20), encryption & corruption checks, SHA-256 content-addressed storage.
2. **Text Extraction / OCR** — PyMuPDF text layer with Unicode NFKC normalization; automatically routes low-text scanned PDFs (`< 30 chars/page`) to Tesseract OCR or Vision LLM.
3. **Structured Data Extraction** — Gemini JSON-schema extractor (cached by SHA-256) with verbatim evidence snippets, automatic fallback to hardened deterministic regex parser, and LLM-vs-rules total cross-check.
4. **Data Normalization** — ISO dates, Indian number formatting (`₹1,01,800.00`) to `Decimal`, normalized invoice/PO numbers (`INV 2026 0042` → `INV20260042`).
5. **Field & Arithmetic Validation** — Required fields, `subtotal − discount + tax + round_off = total` (±₹1), line-item sum check, date sanity, GSTIN format, and AI grounding check.
6. **Duplicate Detection (3-Layer)** — Exact file SHA-256, normalized `(vendor, invoice_number)`, and near-duplicate `(vendor, date, total)`.
7. **Approved Vendor Verification** — GSTIN → exact normalized name/alias → fuzzy match (`difflib`), rejecting unlisted or blocked vendors.
8. **Purchase Order Identification** — Explicit PO reference lookup or implied PO inference from the vendor's open POs.
9. **PO Matching & Tolerance Check** — Computes **remaining balance** across split invoices using `Decimal`; checks variance against `min(remaining * 2%, ₹5,000)` (overridable per PO).
10. **Risk & Exception Analysis** — Aggregates blocking failures and informational warnings into a 0–100 risk score.
11. **Deterministic Decision Engine** — Ordered rule precedence (`R01`–`R10`, `R99`) with templated plain-English explanations.
12. **Record Persistence & Audit** — Re-verifies PO balance under row lock (`SELECT ... FOR UPDATE` on PostgreSQL; per-PO thread lock on SQLite), saves invoice + line items, updates PO status, and appends an immutable `AuditEvent`.

---

## Deterministic Decision Rules

| Rule ID | Condition | Decision |
|---|---|---|
| `R01` | Invalid, empty, oversized, encrypted, or corrupt PDF | `REJECTED` |
| `R02` | Exact duplicate (file SHA-256 or normalized vendor + invoice number) | `REJECTED` |
| `R03` | Vendor not on approved list or status is `blocked` | `REJECTED` |
| `R04` | Missing critical field (vendor, invoice number, or total ≤ 0) | `NEEDS_REVIEW` |
| `R05` | Arithmetic mismatch (`subtotal − discount + tax + round_off ≠ total`) | `NEEDS_REVIEW` |
| `R06` | Cited PO missing, PO vendor mismatch, or no open PO found | `NEEDS_REVIEW` |
| `R07` | Multiple open POs could match (ambiguous implied PO) | `NEEDS_REVIEW` |
| `R08` | Invoice exceeds remaining PO balance beyond tolerance (`2%` / `₹5,000` cap) | `NEEDS_REVIEW` |
| `R09` | Low OCR confidence, unreadable scan without OCR, extractor disagreement, or ungrounded AI amount | `NEEDS_REVIEW` |
| `R10` | Near-duplicate (same vendor, invoice date, and total with a different invoice number) | `NEEDS_REVIEW` |
| `R99` | All deterministic checks pass | `AUTO_APPROVED` |

---

## Database Design & Dual-Dialect Support

Tables managed via SQLAlchemy 2.0 + Alembic (`backend/alembic/versions/0001_initial_schema.py`):
- `vendors`, `purchase_orders` (`Numeric(14,2)`), `processing_runs` (UUID primary key), `run_steps`, `invoices`, `invoice_lines`, `audit_events` (append-only, `AUTOINCREMENT`), and `extraction_cache`.
- **Local Development:** Defaults to SQLite (`backend/data/invoiceiq.db`) with `PRAGMA foreign_keys=ON` and `PRAGMA journal_mode=WAL`.
- **Production (Neon PostgreSQL):** Set `DATABASE_URL` to your Neon connection string (`postgresql://...` or `postgres://...`). InvoiceIQ automatically normalizes it to `postgresql+psycopg://...`, enables `pool_pre_ping=True` and `pool_recycle=300` for Neon serverless scale-to-zero, and uses `SELECT ... FOR UPDATE` row locking on PO balance updates.

---

## Local Setup (SQLite)

```bash
# 1. Backend
cd backend
cp .env.example .env
python3 -m venv venv
venv/bin/pip install -r requirements.txt
venv/bin/alembic upgrade head
venv/bin/python -m app.seed
venv/bin/uvicorn app.main:app --reload --port 8000

# 2. Frontend (optional dev server with hot reload)
cd ../frontend
npm install
npm run dev
```

Open `http://localhost:5173` (or `http://127.0.0.1:8000` once `frontend/dist` is built via `npm run build`).

---

## Neon PostgreSQL Setup

1. Create a free project at [console.neon.tech](https://console.neon.tech).
2. Copy the **Pooled connection string** (e.g. `postgresql://USER:PASSWORD@ep-xxxx-pooler.REGION.aws.neon.tech/neondb?sslmode=require`).
3. Set `DATABASE_URL` in `backend/.env` (locally) or in Render's Environment Variables (production).
4. Initialize schema & idempotent seed (never drops production data):
   ```bash
   cd backend
   DATABASE_URL="postgresql://..." venv/bin/alembic upgrade head
   DATABASE_URL="postgresql://..." venv/bin/python -m app.seed
   ```

---

## Environment Variables

| Variable | Default | Purpose |
|---|---|---|
| `DATABASE_URL` | `sqlite:///.../data/invoiceiq.db` | Neon PostgreSQL URL in production; SQLite locally |
| `GEMINI_API_KEY` | *(empty)* | Optional Google AI Studio key for Gemini extraction & Vision OCR |
| `LLM_MODEL` | `gemini-2.5-flash` | Gemini model ID |
| `TOLERANCE_PCT` | `2` | Default PO overage tolerance percentage |
| `TOLERANCE_ABS` | `5000` | Default absolute PO overage cap (INR) |
| `AUTO_SEED_DEMO` | `true` | Idempotently seed vendors/POs on empty DB (never drops tables) |
| `DEMO_MODE` | `true` | Enables `/api/admin/reset-demo` |
| `DEMO_KEY` | *(empty)* | Optional `X-Demo-Key` header required for `/api/admin/reset-demo` |
| `ALLOW_DESTRUCTIVE_RESET` | `false` | Safety guard blocking `drop_all` on PostgreSQL |
| `STAGE_MIN_VISIBLE_MS` | `450` | Visual pacing for live demo timeline (real `duration_ms` is always recorded) |

---

## OCR & Gemini Setup

- **Gemini AI Extraction:** Add `GEMINI_API_KEY` from Google AI Studio to `.env` / Render env vars. Without a key, InvoiceIQ transparently runs its deterministic parser and displays `Extractor: RULES` in the UI.
- **Tesseract OCR:** Installed automatically inside Docker (`tesseract-ocr`). On macOS local dev, install via `brew install tesseract`.

---

## Running Tests

All automated tests run against an **isolated temporary SQLite database** (`backend/tests/conftest.py`) and never touch local dev data or Neon production:

```bash
cd backend
venv/bin/python -m pytest -v

cd ../frontend
npm run lint
npm run build
```

---

## Docker & Render Deployment

### Docker
```bash
docker build -t invoiceiq .
docker run -p 8000:8000 \
  -e DATABASE_URL="postgresql://USER:PASS@HOST/neondb?sslmode=require" \
  -e GEMINI_API_KEY="your_key" \
  invoiceiq
```

### Render (Blueprint via `render.yaml`)
1. Push repository to GitHub.
2. In Render, choose **New + → Blueprint** and connect `YashwantSinghSonwaniya/InvoiceIQ`.
3. Provide the prompted secrets: `DATABASE_URL` (Neon connection string) and `GEMINI_API_KEY` (optional).
4. Render builds the multi-stage `Dockerfile`, runs `alembic upgrade head` on startup, verifies `/api/health`, and serves both API and React SPA on one origin (no CORS issues, clean SSE streaming).

---

## Demo Scenarios (8 Bundled PDFs)

| # | Scenario | Expected Decision | Rule(s) |
|---|---|---|---|
| 1 | Northwind Traders happy path (`PO-2026-001`, +0.41% within 2% tolerance) | `AUTO_APPROVED` | `R99` |
| 2 | Exact duplicate under renamed file | `REJECTED` | `R02` |
| 3 | Reformatted invoice-number duplicate (`INV 2026 0042`) | `REJECTED` | `R02` |
| 4 | Apex split PO invoice 1 of 2 (`PO-2026-010`, ₹60,003 / ₹1,00,000) | `AUTO_APPROVED` | `R99` |
| 5 | Apex split PO invoice 2 of 2 (₹44,999.30 vs ₹39,997 remaining → +12.5%) | `NEEDS_REVIEW` | `R08` |
| 6 | Scanned Bluestone invoice without PO (`PO-2026-011` inferred) | `AUTO_APPROVED` *(with OCR/Vision)* / `NEEDS_REVIEW` *(without OCR)* | `R99` / `R09` |
| 7 | Unapproved vendor (`Globex Consulting LLP`) | `REJECTED` | `R03` |
| 8 | Missing invoice number (`Contoso Stationers`) | `NEEDS_REVIEW` | `R04` |

---

## Known Limitations & Assumptions
- **Single-user demo mode:** No authentication/RBAC layer; reviewer names are entered in the review form.
- **Currency:** INR (`₹`) with Indian GST (CGST/SGST/IGST).
- **Single worker:** Uvicorn runs with `--workers 1` so background pipeline threads and SSE tailing work reliably with minimal infrastructure.
- **3-Way Match (GRN):** Planned as a next iteration once ERP goods-receipt feeds are connected.
