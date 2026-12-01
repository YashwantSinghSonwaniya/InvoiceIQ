# InvoiceIQ — Test & Verification Report

**Date:** 2026-12-01  
**Environment:** macOS, Python 3.13.5 (`backend/venv`), Node v22.20.0, `pytest 9.2.0`, `oxlint 1.94.0`, `vite 8.4.0`

---

## 1. Automated Tests Executed

### Backend Test Suite
- **Command:** `cd backend && venv/bin/python -m pytest -v`
- **Database Isolation:** Temporary SQLite DB created in `backend/tests/conftest.py` (never touches dev DB or Neon production).
- **Result:** **11 passed, 0 failed** (`2.46s`).

| Test | Coverage | Status |
|---|---|---|
| `test_normalization_helpers` | Indian money parsing, `Decimal` rounding, invoice number normalization, Unicode NFKC ligatures, dates, GSTIN | PASSED |
| `test_neon_database_url_normalization_and_safety_guard` | `postgres://` and `postgresql://` → `postgresql+psycopg://`, query param preservation, destructive `drop_all` guard on PostgreSQL | PASSED |
| `test_all_demo_scenarios_deterministic_and_po_metrics` | All 8 demo scenarios in order, rule IDs (`R02`, `R03`, `R04`, `R08`, `R09`, `R99`), `PO-2026-001` approved overage (`100.4%`, `overage=950.00`, `remaining=0.00`), `PO-2026-010` split balance | PASSED |
| `test_tolerance_boundaries_and_absolute_cap` | Exact `2.00%` pass, `2.01%` fail (`R08`), `₹5,000` absolute cap on ₹5,00,000 PO (`₹5,05,000` pass vs `₹5,05,001` fail) | PASSED |
| `test_dashboard_and_review_queue_consistency` | Regression test for BUG-01: `open_exceptions`, `by_status["NEEDS_REVIEW"]`, and `GET /api/invoices?status=needs_review` match before and after human approval, and ignore failed runs | PASSED |
| `test_concurrent_split_po_invoices_cannot_double_consume_balance` | Regression test for BUG-04: 2 concurrent ₹60,000 invoices against ₹1,00,000 PO → exactly 1 `AUTO_APPROVED` + 1 `NEEDS_REVIEW` (`R08`), PO balance stays ₹60,000 / ₹40,000 | PASSED |
| `test_concurrent_duplicate_review_requests` | 2 concurrent approvals on same `needs_review` invoice → `[200, 409]` | PASSED |
| `test_invalid_empty_and_oversized_files_rejected` | Non-PDF bytes & 0-byte file cleanly rejected (`R01`) | PASSED |
| `test_llm_hallucinated_total_caught_by_grounding` | Injected hallucinated LLM total caught by grounding guardrail (`R09` → `NEEDS_REVIEW`) | PASSED |
| `test_api_sse_reconnect_archive_and_audit` | `/api/health` dialect check, SSE `step` + `done` events, `Last-Event-ID` reconnect replay, soft archive preserving append-only audit events | PASSED |
| `test_alembic_fresh_migration` | Fresh `alembic upgrade head` on clean SQLite DB | PASSED |

### Alembic CLI Verification
- **Command:** `DATABASE_URL=sqlite:////tmp/invoiceiq_alembic_test.db venv/bin/alembic upgrade head && alembic current`
- **Result:** **PASSED** (`0001_initial_schema (head)`).

### Frontend Lint & Production Build
- **Command:** `cd frontend && npm run lint && npm run build`
- **Lint (`oxlint`):** **0 errors**, 7 informational `react(set-state-in-effect)` warnings. (Fixed `no-unsafe-optional-chaining` in `RunInspector.jsx` and unused import in `ReferenceData.jsx`.)
- **Build (`vite build`):** **PASSED** in `744ms` (`dist/index.html`, `14.63 kB` CSS, `809.41 kB` JS).

### Docker Build
- **Status:** **Not executed locally** — `docker` CLI is not installed on this macOS host (`docker not found`). `Dockerfile` and `render.yaml` were reviewed and updated to run `alembic upgrade head` before `uvicorn`.

---

## 2. Bugs Discovered & Fixed

1. **BUG-01 (Fixed):** Dashboard "Needs Review" count could diverge from "Open Exceptions" and Review Queue after approvals/archives or failed runs. Fixed in `backend/app/analytics.py` and `frontend/src/pages/Dashboard.jsx`.
2. **BUG-02 (Fixed):** PO utilisation > 100% used float division in `reference.py`, lacked an explicit `within tolerance` overage indicator, and could overflow stacked bars in `RunInspector.jsx`. Fixed with `Decimal` `compute_po_metrics()` and capped bars + overage badge.
3. **BUG-03 (Fixed):** Database layer was SQLite-only and lacked Neon PostgreSQL support, `psycopg`, connection pooling, and Alembic migrations. Fixed in `config.py`, `database.py`, `seed.py`, `requirements.txt`, and `alembic/`.
4. **BUG-04 (Fixed):** Concurrent split invoices against the same PO or concurrent human review requests could race on remaining balance. Fixed with `SELECT ... FOR UPDATE` (PostgreSQL) + per-PO/invoice locks (SQLite) and atomic re-verification in `orchestrator.py` and `invoice_state.py`.
5. **BUG-05 (Fixed):** Pytest ran destructively against the default runtime DB. Isolated to temporary SQLite DB in `tests/conftest.py` and added PostgreSQL destructive-reset guard in `seed.py`.
6. **BUG-06 (Fixed):** Unsafe optional chaining in `RunInspector.jsx:171` and unused import in `ReferenceData.jsx:9`.
7. **BUG-07 (Fixed):** Pydantic v1 `class Config` deprecation warnings in `schemas.py`.

---

## 3. Remaining Known Issues / Verification Pending User Environment

1. **Live Neon PostgreSQL connectivity test:** Not run from this workspace because no live Neon `DATABASE_URL` was provided. Dialect normalization, engine pooling, `FOR UPDATE` locking, and Alembic migration structure are implemented and ready; run `alembic upgrade head` against your Neon URL during deployment.
2. **Docker image build:** Not executed locally because `docker` is not installed on this machine; Render will build it from `Dockerfile` directly.
3. **Local Tesseract binary:** `tesseract` is not installed on this macOS host (though it IS installed inside `Dockerfile`). Locally without `GEMINI_API_KEY` or `brew install tesseract`, Scenario 6 (scanned PDF) safely routes to `NEEDS_REVIEW` (`R09`).

---

## 4. Manual 5-Minute Live Demo Checklist

- [ ] Verify `/api/health` shows `status: ok`, `db_dialect: postgresql` (on Render/Neon) or `sqlite` (locally), and `ocr_available: true` (in Docker) or `llm_configured: true`.
- [ ] Click **Reset Demo Data** in the sidebar to start from a clean seeded state.
- [ ] Run **Scenario 1 (Northwind happy path)** → watch 12 live stages → `AUTO_APPROVED`, PO-2026-001 shows `100.4% (+₹950 within tol.)`.
- [ ] Run **Scenario 2 or 3 (Duplicate)** → `REJECTED (R02)` citing the original run.
- [ ] Run **Scenario 4 (Apex Split A)** → `AUTO_APPROVED` (PO-2026-010 at 60.0%), then **Scenario 5 (Apex Split B)** → `NEEDS_REVIEW (R08)` over remaining balance.
- [ ] Open **Review Queue** → verify count matches Dashboard **Open Exceptions (1)** → approve or reject Split B with a comment → verify Open Exceptions drops to `0` and Audit Trail logs the human action.
- [ ] Run **Scenario 6 (Scanned Bluestone)** or **Scenario 7 (Globex Unapproved Vendor)** → show OCR / implied PO or instant vendor rejection.
- [ ] Open **Dashboard** & **Audit Trail** → click any historical run to demonstrate full persisted replay.
