# InvoiceIQ — Engineering Audit Findings

**Audit Date:** 2026-12-01  
**Baseline Commit:** `1939c0e`  
**Baseline Test Result:** `5 passed` (`venv/bin/python -m pytest -v`)  
**Baseline Frontend Lint:** `0 errors, 9 warnings` (`npm run lint` / `oxlint`)

---

## Confirmed Bugs

### BUG-01 — Dashboard "Needs Review" vs. "Open Exceptions" & Review Queue Inconsistency
- **Severity:** High
- **Location:** `backend/app/analytics.py:14-40`, `frontend/src/pages/Dashboard.jsx:100-140`, `frontend/src/pages/Analytics.jsx:40-55`
- **Root Cause:**
  1. `analytics.py:17` counts `by_decision = Counter(r.decision for r in runs if r.decision)` across **all** historical `ProcessingRun` rows — including `failed` runs that never persisted an invoice and runs whose invoice was subsequently human-approved, human-rejected, or archived.
  2. `analytics.py:24` counts `open_exceptions` from active non-archived `Invoice` rows with `status == "needs_review"`.
  3. After a reviewer approves, rejects, or archives a `needs_review` invoice, the Dashboard pie chart still shows `Needs Review: 1` while `Open Exceptions` shows `0` and the Review Queue displays "All caught up".
- **Reproduction:** Run `split_po_a`, then `split_po_b` (`NEEDS_REVIEW`). Approve or archive `split_po_b`. Open Dashboard → Decision Outcomes shows `Needs Review: 1`, Open Exceptions shows `0`, Review Queue is empty.
- **Recommended Fix:**
  - Restrict run decision metrics strictly to `status == "completed"` runs whose linked invoice is not archived (or report both `system_decisions` and `current_invoice_statuses` explicitly).
  - Ensure `open_exceptions` uses the exact same query predicate as `GET /api/invoices?status=needs_review` (`Invoice.status == "needs_review"` and `Invoice.is_archived == False`).
  - Surface clear labels in Dashboard/Analytics so historical system decisions and active open exceptions are never conflated.
- **Regression Tests Needed:** Approve a `needs_review` invoice, archive a `needs_review` invoice, and simulate a `failed` run; verify `open_exceptions` matches `GET /api/invoices?status=needs_review` in every case.

---

### BUG-02 — PO Utilisation > 100% Uses Float Division and Lacks Explicit Approved-Overage Distinction
- **Severity:** Medium
- **Location:** `backend/app/routers/reference.py:55`, `backend/app/analytics.py:45`, `frontend/src/components/RunInspector.jsx:295-315`, `frontend/src/pages/ReferenceData.jsx:78-88`
- **Root Cause:**
  - `PO-2026-001` (₹2,32,100) matched `INV-2026-0042` (₹2,33,050) — a valid `+₹950` (`+0.41%`) overage within the `2% / ₹5,000` tolerance.
  - `reference.py:55` computes `round(float(invoiced) / amt * 100, 1)` using floating-point division instead of `Decimal`.
  - API responses do not expose `overage_amount` or `within_tolerance_overage`, so the UI displays `100.4%` without explaining that the overage was legitimately approved within tolerance.
  - In `RunInspector.jsx:295-315`, two side-by-side `.progress-fill` segments (`invoiced_before` + `invoice_amount`) can exceed 100% combined width inside `.progress-track`.
- **Recommended Fix:**
  - Compute `invoiced_amount`, `remaining_amount` (floored at `Decimal("0.00")`), `overage_amount`, and `utilisation_pct` purely with `Decimal` in `invoice_state.py`.
  - Return `overage_amount` and `has_approved_overage` in `/api/purchase-orders` and `/api/analytics/summary`.
  - Cap visual bar widths to 100% (including stacked segments in `RunInspector.jsx`) and display an explicit `Within tolerance (+₹950.00)` badge when approved spend exceeds the PO face value.
- **Regression Tests Needed:** Verify `PO-2026-001` after `happy_path` reports `invoiced=233050.00`, `remaining=0.00`, `overage=950.00`, `utilisation_pct=100.4`, `has_approved_overage=True`, `status="fully_invoiced"`.

---

### BUG-03 — SQLite-Only Database Layer Incompatible with Neon PostgreSQL
- **Severity:** High
- **Location:** `backend/app/database.py:6-18`, `backend/app/config.py:23`, `backend/requirements.txt`
- **Root Cause:**
  - `create_engine()` unconditionally passes `connect_args={"check_same_thread": False, "timeout": 30}` and registers a connect listener executing SQLite `PRAGMA` statements — both fail on PostgreSQL.
  - `DATABASE_URL` does not normalize `postgres://` or `postgresql://` strings to `postgresql+psycopg://`.
  - No `pool_pre_ping=True` or `pool_recycle` for Neon serverless connection lifecycle.
  - `psycopg[binary]` and `alembic` are missing from `requirements.txt`.
- **Recommended Fix:**
  - Add dialect-aware engine creation in `database.py` (SQLite keeps `check_same_thread=False`, WAL, and `foreign_keys=ON`; PostgreSQL uses `postgresql+psycopg://`, `pool_pre_ping=True`, `pool_recycle=300`, `pool_size=5`, `max_overflow=10`).
  - Add Alembic baseline migration + safe startup path that never drops production tables.
- **Regression Tests Needed:** Test URL normalization (`postgres://`, `postgresql://`, `postgresql+psycopg://`, `sqlite:///...`), engine options per dialect, and fresh SQLite/Alembic initialization.

---

### BUG-04 — Concurrent Split Invoices Against the Same PO Can Double-Consume Remaining Balance
- **Severity:** High
- **Location:** `backend/app/pipeline/orchestrator.py:130-210`, `backend/app/pipeline/stages.py:720-760`, `backend/app/services/invoice_state.py:51-95`
- **Root Cause:**
  - `stage_po_match` reads `compute_po_balances(db, po)` and commits the step; `_stage_persist` later inserts the `AUTO_APPROVED` invoice in a separate transaction without locking the `PurchaseOrder` row.
  - Two concurrent runs (e.g., two ₹60,000 invoices against a ₹1,00,000 PO) can both observe ₹1,00,000 remaining and both auto-approve, pushing utilisation to ₹1,20,000.
  - Concurrent `POST /api/invoices/{id}/review` requests can similarly race before commit.
- **Recommended Fix:**
  - Lock the `PurchaseOrder` row (`SELECT ... FOR UPDATE` on PostgreSQL; per-PO `threading.Lock` on SQLite) during the atomic persist/re-verification step and during `review_invoice`.
  - Re-check remaining PO balance under the lock before persisting `auto_approved`; if a concurrent run already consumed the balance beyond tolerance, deterministically downgrade the second run to `NEEDS_REVIEW` (`R08`) and record the exact rule + audit event.
- **Regression Tests Needed:** Launch two concurrent threads submitting invoices against the same PO whose sum exceeds tolerance; assert at most one is `AUTO_APPROVED` and the other is `NEEDS_REVIEW` (`R08`), and PO balance is never over-consumed. Also test concurrent duplicate review requests.

---

### BUG-05 — Automated Tests Mutate the Default Runtime Database
- **Severity:** High
- **Location:** `backend/tests/test_pipeline_and_api.py:29-31`, `backend/app/seed.py:48-52`
- **Root Cause:**
  - The pytest `autouse` fixture calls `reset_database()` directly against `app.database.engine` (`backend/data/invoiceiq.db` or `DATABASE_URL` from the environment!). If `DATABASE_URL` points to Neon production, running pytest would drop production tables.
- **Recommended Fix:**
  - Create `backend/tests/conftest.py` that forces an isolated temporary SQLite database (`tmp_path / "test_invoiceiq.db"`) before importing `app`.
  - Guard `reset_database()` so it refuses to run `drop_all` on PostgreSQL unless `ALLOW_DESTRUCTIVE_RESET=true` is explicitly set.

---

### BUG-06 — Unsafe Optional Chaining in `RunInspector.jsx` & Frontend Lint Warnings
- **Severity:** Medium
- **Location:** `frontend/src/components/RunInspector.jsx:171`, `frontend/src/pages/ReferenceData.jsx:9`, `frontend/src/hooks/useRunStream.js:29`
- **Root Cause:**
  - `(invoice?.source_type || stepMap.text_layer?.details?.source_type).toUpperCase()` can throw `TypeError` when both are undefined (flagged by `oxlint` `no-unsafe-optional-chaining`).
  - Unused `formatDate` import in `ReferenceData.jsx`.
- **Recommended Fix:** Guard with `String(... || "").toUpperCase()` and clean up lint warnings.

---

### BUG-07 — Pydantic v2 Deprecation Warnings in `schemas.py`
- **Severity:** Low
- **Location:** `backend/app/schemas.py:15,30,50`
- **Root Cause:** Uses Pydantic v1 `class Config: from_attributes = True` instead of `model_config = ConfigDict(from_attributes=True)`.
- **Recommended Fix:** Update to `ConfigDict(from_attributes=True)`.

---

## Possible Risks (Not Broken Today, Worth Hardening)

1. **Filename sanitization in `GET /api/runs/{id}/file` and `POST /api/runs`:** `Path(filename).name` prevents directory traversal, but control characters or quotes in `filename_original` should be stripped before storing or sending in `Content-Disposition`.
2. **Production demo reset protection:** `/api/admin/reset-demo` is gated by `DEMO_MODE`, which defaults to `true`. On Render production with Neon, `DEMO_MODE` should still work if desired for demo resets, OR be protected by `DEMO_KEY` — and never run destructively on startup.
3. **Single-worker constraint:** Background pipeline runs use `threading.Thread`, which works reliably with `--workers 1` on both SQLite and PostgreSQL. Document clearly in `README.md` and `Dockerfile`.
