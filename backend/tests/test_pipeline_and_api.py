"""Comprehensive automated test suite for InvoiceIQ:
rules, Decimal tolerance boundaries, all 8 demo scenarios, dashboard/review-queue
consistency, concurrent split PO locking, SSE streaming & reconnection,
Neon/PostgreSQL URL normalization, Alembic migration, and security checks.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

import pymupdf
import pytest
from fastapi.testclient import TestClient

from app.config import normalize_database_url
from app.database import Base, SessionLocal, engine, is_sqlite_url
from app.extractors.schema import ExtractedInvoice
from app.main import app
from app.models import AuditEvent, Invoice, ProcessingRun, PurchaseOrder, Vendor
from app.normalize import (
    is_valid_gstin,
    normalize_company,
    normalize_invoice_number,
    parse_date,
    to_money,
)
from app.pipeline.orchestrator import create_run, execute_run_sync
from app.pipeline.stages import stage_po_match
from app.pipeline.types import NormalizedInvoice, PipelineContext
from app.seed import reset_database, reset_demo_data
from app.services.invoice_state import compute_po_balances, compute_po_metrics

BACKEND_DIR = Path(__file__).resolve().parent.parent
SAMPLES_DIR = BACKEND_DIR / "samples"


@pytest.fixture(autouse=True)
def clean_db():
    Base.metadata.create_all(bind=engine)
    reset_demo_data()
    yield


def _make_simple_pdf(text: str) -> Path:
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    page.insert_text((50, 72), text, fontsize=11)
    fd, path_str = tempfile.mkstemp(suffix=".pdf")
    os.close(fd)
    doc.save(path_str)
    doc.close()
    return Path(path_str)


# ---------------------------------------------------------------------------
# 1. Normalization & Neon/PostgreSQL URL helpers
# ---------------------------------------------------------------------------
def test_normalization_helpers():
    assert to_money("₹1,01,800.00") == Decimal("101800.00")
    assert to_money("- 2,000.00") == Decimal("-2000.00")
    assert to_money("Rs. 55,370") == Decimal("55370.00")
    assert to_money("not-a-number") is None

    assert normalize_invoice_number("INV-2026-0042") == "INV20260042"
    assert normalize_invoice_number("inv 2026 0042") == "INV20260042"
    assert normalize_invoice_number("INV/2026/0042") == "INV20260042"

    assert normalize_company("Northwind Traders Pvt. Ltd.") == "northwind traders"
    assert normalize_company("Apex O\ufb03ce Supplies") == "apex office supplies"

    assert str(parse_date("30 Nov 2026")) == "2026-11-30"
    assert str(parse_date("28/11/2026")) == "2026-11-28"
    assert is_valid_gstin("07AABCN1234F1Z5")
    assert not is_valid_gstin("INVALID123")


def test_neon_database_url_normalization_and_safety_guard():
    neon_pg = "postgresql://user:pass@ep-cool-pooler.ap-southeast-1.aws.neon.tech/neondb?sslmode=require"
    assert normalize_database_url(neon_pg) == (
        "postgresql+psycopg://user:pass@ep-cool-pooler.ap-southeast-1.aws.neon.tech/neondb?sslmode=require"
    )
    legacy_pg = "postgres://user:pass@host/db?sslmode=require"
    assert normalize_database_url(legacy_pg) == "postgresql+psycopg://user:pass@host/db?sslmode=require"
    assert normalize_database_url("postgresql+psycopg://user:pass@host/db") == "postgresql+psycopg://user:pass@host/db"
    assert is_sqlite_url("sqlite:///tmp/test.db")
    assert not is_sqlite_url(normalize_database_url(neon_pg))

    # Safety guard: reset_database refuses drop_all on PostgreSQL unless ALLOW_DESTRUCTIVE_RESET=true
    with patch("app.seed.IS_POSTGRES", True), patch("app.seed.ALLOW_DESTRUCTIVE_RESET", False):
        with pytest.raises(RuntimeError, match="Refusing destructive drop_all"):
            reset_database()


# ---------------------------------------------------------------------------
# 2. All 8 demo scenarios + PO utilisation > 100% approved overage verification
# ---------------------------------------------------------------------------
def test_all_demo_scenarios_deterministic_and_po_metrics():
    manifest = json.loads((SAMPLES_DIR / "manifest.json").read_text())

    with patch("app.pipeline.stages.is_llm_configured", return_value=False), \
         patch("app.extractors.llm.is_llm_configured", return_value=False):
        results = {}
        for item in manifest:
            pdf = SAMPLES_DIR / item["file"]
            fname = item.get("upload_as", item["file"])
            with SessionLocal() as db:
                run = create_run(db, fname, source="sample", sample_id=item["id"])
            done = execute_run_sync(run.id, pdf, fname, pace_ms=0)
            results[item["id"]] = done

        assert results["happy_path"].decision == "AUTO_APPROVED"
        assert results["duplicate_renamed"].decision == "REJECTED"
        assert any(r["rule_id"] == "R02" for r in results["duplicate_renamed"].reasons)

        assert results["duplicate_reformatted"].decision == "REJECTED"
        assert any(r["rule_id"] == "R02" for r in results["duplicate_reformatted"].reasons)

        assert results["split_po_a"].decision == "AUTO_APPROVED"
        assert results["split_po_b"].decision == "NEEDS_REVIEW"
        assert any(r["rule_id"] == "R08" for r in results["split_po_b"].reasons)

        assert results["unapproved_vendor"].decision == "REJECTED"
        assert any(r["rule_id"] == "R03" for r in results["unapproved_vendor"].reasons)

        assert results["missing_fields"].decision == "NEEDS_REVIEW"
        assert any(r["rule_id"] == "R04" for r in results["missing_fields"].reasons)

        # Scanned PDF without Tesseract/LLM routes safely to NEEDS_REVIEW (R09)
        assert results["scanned_implied_po"].decision in ("AUTO_APPROVED", "NEEDS_REVIEW")
        if results["scanned_implied_po"].decision == "NEEDS_REVIEW":
            assert any(r["rule_id"] == "R09" for r in results["scanned_implied_po"].reasons)

        # Verify PO-2026-001 approved overage within 2% tolerance:
        # PO ₹2,32,100, Invoice ₹2,33,050 -> overage ₹950, remaining ₹0.00 (never negative), 100.4%
        with SessionLocal() as db:
            po1 = db.query(PurchaseOrder).filter_by(po_number="PO-2026-001").first()
            m1 = compute_po_metrics(db, po1)
            assert m1["invoiced_amount"] == Decimal("233050.00")
            assert m1["remaining_amount"] == Decimal("0.00")
            assert m1["overage_amount"] == Decimal("950.00")
            assert m1["utilisation_pct"] == 100.4
            assert m1["has_approved_overage"] is True
            assert po1.status == "fully_invoiced"

            # Verify PO-2026-010 balance reflects split_po_a (₹60,003) and NOT split_po_b (held in review)
            po10 = db.query(PurchaseOrder).filter_by(po_number="PO-2026-010").first()
            invoiced, remaining = compute_po_balances(db, po10)
            assert invoiced == Decimal("60003.00")
            assert remaining == Decimal("39997.00")
            assert po10.status == "partially_invoiced"


# ---------------------------------------------------------------------------
# 3. Tolerance boundaries: exact 2.00%, 2.01%, and ₹5,000 absolute cap
# ---------------------------------------------------------------------------
def test_tolerance_boundaries_and_absolute_cap():
    with SessionLocal() as db:
        vendor = db.query(Vendor).filter_by(gstin="07AABCN1234F1Z5").first()
        big_po = PurchaseOrder(
            po_number="PO-2026-BIG",
            vendor_id=vendor.id,
            amount=Decimal("500000.00"),
            status="open",
            issued_on=date(2026, 11, 1),
        )
        small_po = PurchaseOrder(
            po_number="PO-2026-SMALL",
            vendor_id=vendor.id,
            amount=Decimal("100000.00"),
            status="open",
            issued_on=date(2026, 11, 1),
        )
        db.add_all([big_po, small_po])
        db.commit()

        def run_match(po_obj, inv_total: Decimal):
            ctx = PipelineContext(run_id="t", filename_original="t.pdf", incoming_path=Path("t.pdf"))
            ctx.vendor_match = {"matched": True, "vendor_id": vendor.id, "vendor_name": vendor.name}
            ctx.po_match = {"matched": True, "po_id": po_obj.id, "po_number": po_obj.po_number, "match_type": "explicit"}
            ctx.normalized = NormalizedInvoice(total=inv_total)
            res = stage_po_match(ctx, db)
            return res, ctx

        # 2.00% exact on ₹1,00,000 -> ₹1,02,000 PASSES (within tolerance)
        res, ctx = run_match(small_po, Decimal("102000.00"))
        assert ctx.po_match["within_tolerance"] is True
        assert res.status == "warning"

        # 2.01% on ₹1,00,000 -> ₹1,02,010 FAILS (R08)
        res, ctx = run_match(small_po, Decimal("102010.00"))
        assert ctx.po_match["within_tolerance"] is False
        assert any(f.rule_id == "R08" for f in ctx.findings)

        # Absolute cap ₹5,000 on ₹5,00,000 (2% would be ₹10,000, cap limits it to ₹5,000):
        # ₹5,05,000 PASSES
        res, ctx = run_match(big_po, Decimal("505000.00"))
        assert ctx.po_match["within_tolerance"] is True

        # ₹5,05,001 FAILS (exceeds ₹5,000 cap even though 1.00% < 2%)
        res, ctx = run_match(big_po, Decimal("505001.00"))
        assert ctx.po_match["within_tolerance"] is False
        assert any(f.rule_id == "R08" for f in ctx.findings)


# ---------------------------------------------------------------------------
# 4. Dashboard & Review Queue consistency regression test (BUG-01)
# ---------------------------------------------------------------------------
def test_dashboard_and_review_queue_consistency():
    client = TestClient(app)

    with patch("app.pipeline.stages.is_llm_configured", return_value=False), \
         patch("app.extractors.llm.is_llm_configured", return_value=False):
        for sid in ("split_po_a", "split_po_b"):
            entry = next(s for s in client.get("/api/samples").json() if s["id"] == sid)
            pdf = SAMPLES_DIR / entry["file"]
            with SessionLocal() as db:
                run = create_run(db, entry["file"], source="sample", sample_id=sid)
            execute_run_sync(run.id, pdf, entry["file"], pace_ms=0)

    # Also insert a failed run (no invoice) — must NOT inflate open_exceptions
    with SessionLocal() as db:
        db.add(ProcessingRun(filename_original="broken.pdf", status="failed", decision="NEEDS_REVIEW"))
        db.commit()

    def assert_consistent():
        stats = client.get("/api/analytics/summary").json()
        queue = client.get("/api/invoices", params={"status": "needs_review"}).json()
        assert stats["open_exceptions"] == len(queue)
        assert stats["needs_review"] == len(queue)
        status_map = {item["key"]: item["value"] for item in stats["by_status"]}
        assert status_map["NEEDS_REVIEW"] == len(queue)
        return stats, queue

    # Before review: 1 open exception
    stats, queue = assert_consistent()
    assert len(queue) == 1
    inv_id = queue[0]["id"]

    # Approve the exception -> open_exceptions and by_status["NEEDS_REVIEW"] both drop to 0!
    resp = client.post(
        f"/api/invoices/{inv_id}/review",
        json={"action": "approve", "comment": "Controller approved split overage", "reviewer": "Priya"},
    )
    assert resp.status_code == 200
    stats, queue = assert_consistent()
    assert len(queue) == 0
    assert stats["human_approved"] == 1


# ---------------------------------------------------------------------------
# 5. Concurrent split PO billing & concurrent review protection (BUG-04)
# ---------------------------------------------------------------------------
def test_concurrent_split_po_invoices_cannot_double_consume_balance():
    pdf1 = _make_simple_pdf(
        "Apex Office Supplies\nGSTIN 29AAGCA5678K1Z2\n"
        "Invoice No. CONC-001\nInvoice Date 20 Nov 2026\nDue Date 20 Dec 2026\nPO Number PO-2026-010\n"
        "Subtotal 60,000.00\nGrand Total 60,000.00\n"
    )
    pdf2 = _make_simple_pdf(
        "Apex Office Supplies\nGSTIN 29AAGCA5678K1Z2\n"
        "Invoice No. CONC-002\nInvoice Date 21 Nov 2026\nDue Date 21 Dec 2026\nPO Number PO-2026-010\n"
        "Subtotal 60,000.00\nGrand Total 60,000.00\n"
    )
    try:
        with SessionLocal() as db:
            r1 = create_run(db, "conc1.pdf")
            r2 = create_run(db, "conc2.pdf")

        def run_one(args):
            rid, p, name = args
            return execute_run_sync(rid, p, name, pace_ms=0)

        with ThreadPoolExecutor(max_workers=2) as pool:
            res1, res2 = list(pool.map(run_one, [(r1.id, pdf1, "conc1.pdf"), (r2.id, pdf2, "conc2.pdf")]))

        decisions = sorted([res1.decision, res2.decision])
        assert decisions == ["AUTO_APPROVED", "NEEDS_REVIEW"], f"Expected 1 approved + 1 review, got {decisions}"

        with SessionLocal() as db:
            po10 = db.query(PurchaseOrder).filter_by(po_number="PO-2026-010").first()
            invoiced, remaining = compute_po_balances(db, po10)
            assert invoiced == Decimal("60000.00")
            assert remaining == Decimal("40000.00")
    finally:
        pdf1.unlink(missing_ok=True)
        pdf2.unlink(missing_ok=True)


def test_concurrent_duplicate_review_requests():
    client = TestClient(app)
    entry = next(s for s in client.get("/api/samples").json() if s["id"] == "missing_fields")
    pdf = SAMPLES_DIR / entry["file"]
    with SessionLocal() as db:
        run = create_run(db, entry["file"], source="sample", sample_id="missing_fields")
    execute_run_sync(run.id, pdf, entry["file"], pace_ms=0)

    queue = client.get("/api/invoices", params={"status": "needs_review"}).json()
    inv_id = queue[0]["id"]

    def submit(_):
        return client.post(
            f"/api/invoices/{inv_id}/review",
            json={"action": "approve", "comment": "Approved after vendor confirmation", "reviewer": "Analyst"},
        ).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        codes = sorted(list(pool.map(submit, [1, 2])))
    assert codes == [200, 409]


# ---------------------------------------------------------------------------
# 6. Invalid / empty / oversized PDFs & AI grounding guardrail
# ---------------------------------------------------------------------------
def test_invalid_empty_and_oversized_files_rejected():
    # Non-PDF bytes
    with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as f:
        f.write(b"not a pdf")
        fake_path = Path(f.name)
    # 0-byte file
    with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as f:
        empty_path = Path(f.name)

    try:
        for p, name in ((fake_path, "fake.pdf"), (empty_path, "empty.pdf")):
            with SessionLocal() as db:
                run = create_run(db, name, source="upload")
            done = execute_run_sync(run.id, p, name, pace_ms=0)
            assert done.status == "completed"
            assert done.decision == "REJECTED"
            assert any(r["rule_id"] == "R01" for r in done.reasons)
    finally:
        fake_path.unlink(missing_ok=True)
        empty_path.unlink(missing_ok=True)


def test_llm_hallucinated_total_caught_by_grounding():
    fake_llm = ExtractedInvoice(
        vendor_name="Northwind Traders Pvt Ltd",
        vendor_gstin="07AABCN1234F1Z5",
        invoice_number="INV-2026-0042",
        invoice_date="30 Nov 2026",
        due_date="30 Dec 2026",
        po_number="PO-2026-001",
        subtotal=197500.0,
        tax_total=35550.0,
        total=999999.0,  # hallucinated total not in PDF!
    )
    pdf = SAMPLES_DIR / "01_northwind_INV-2026-0042.pdf"
    with patch("app.pipeline.stages.extract_with_llm", return_value=(fake_llm, None)):
        with SessionLocal() as db:
            run = create_run(db, pdf.name, source="upload")
        done = execute_run_sync(run.id, pdf, pdf.name, pace_ms=0)
        assert done.decision == "NEEDS_REVIEW"
        assert "R09" in {r["rule_id"] for r in done.reasons}


# ---------------------------------------------------------------------------
# 7. API, SSE streaming + Last-Event-ID reconnect, soft archive & Alembic fresh DB
# ---------------------------------------------------------------------------
def test_api_sse_reconnect_archive_and_audit():
    client = TestClient(app)

    h = client.get("/api/health")
    assert h.status_code == 200
    assert h.json()["status"] == "ok"
    assert h.json()["db_dialect"] == "sqlite"

    entry = next(s for s in client.get("/api/samples").json() if s["id"] == "happy_path")
    pdf = SAMPLES_DIR / entry["file"]
    with SessionLocal() as db:
        run = create_run(db, entry["file"], source="sample", sample_id="happy_path")
    execute_run_sync(run.id, pdf, entry["file"], pace_ms=0)

    # First SSE stream
    with client.stream("GET", f"/api/runs/{run.id}/events") as resp:
        assert resp.status_code == 200
        body = "".join(resp.iter_text())
        assert "event: step" in body
        assert "event: done" in body

    # Reconnect with Last-Event-ID -> still replays steps cleanly and emits done
    with client.stream("GET", f"/api/runs/{run.id}/events", headers={"Last-Event-ID": "5"}) as resp:
        assert resp.status_code == 200
        body = "".join(resp.iter_text())
        assert "event: step" in body
        assert "event: done" in body

    # Soft archive preserves audit trail and releases PO balance
    invs = client.get("/api/invoices").json()
    inv_id = invs[0]["id"]
    assert client.post(f"/api/invoices/{inv_id}/archive").status_code == 200

    with SessionLocal() as db:
        events = db.query(AuditEvent).filter_by(invoice_id=inv_id).all()
        assert len(events) >= 2  # system_auto_approved + invoice_archived


def test_alembic_fresh_migration(tmp_path):
    db_file = tmp_path / "fresh_alembic.db"
    env = os.environ.copy()
    env["DATABASE_URL"] = f"sqlite:///{db_file}"
    res = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=str(BACKEND_DIR),
        env=env,
        capture_output=True,
        text=True,
    )
    assert res.returncode == 0, res.stderr
    assert db_file.exists()


def test_discount_taxable_8col_lines_and_date_terms_conflict():
    """Verify 8-column Invoiceo-style tables extract discount, taxable_amount, and all lines,
    and that a >365-day due date conflicting with stated payment terms triggers human review
    without mutating the invoice dates.
    """
    from app.extractors.regex import extract_with_rules

    invoiceo_text = """
Northwind Traders Pvt Ltd
GSTIN: 07AABCN1234F1Z5
INVOICE
Invoice no. NW-DISC-001
Date 30 Nov 2026
Due date 19 Jan 2029
PO Number PO-2026-002
#
ITEM
HSN/SAC
QTY
RATE
DISC.
TAXABLE
AMOUNT
1
Sev, 205 kg pac
-
10 PAC
1,450.00
2%
14,210.00
14,210.00
2
Potato, 15 kg kgs
-
20 KGS
2,100.00
2%
41,160.00
41,160.00
Subtotal
56,500.00
Discount
- 1,130.00
Taxable amount
55,370.00
Grand total
₹55,370.00
NOTES
Payment within 21 days of the invoice date.
"""
    ext = extract_with_rules(invoiceo_text)
    assert ext.subtotal == 56500.0
    assert ext.discount == 1130.0
    assert ext.taxable_amount == 55370.0
    assert ext.total == 55370.0
    assert len(ext.line_items) == 2
    assert ext.line_items[0].description == "Sev, 205 kg pac"
    assert ext.line_items[0].quantity == 10.0
    assert ext.line_items[0].amount == 14210.0
    assert ext.line_items[1].description == "Potato, 15 kg kgs"
    assert ext.line_items[1].amount == 41160.0

    # End-to-end run: approved vendor + >365d due date conflicting with 21-day terms -> NEEDS_REVIEW (R09)
    pdf = _make_simple_pdf(invoiceo_text)
    try:
        with SessionLocal() as db:
            run = create_run(db, "nw_disc.pdf")
        done = execute_run_sync(run.id, pdf, "nw_disc.pdf", pace_ms=0)
        assert done.decision == "NEEDS_REVIEW"
        assert any(r["code"] == "DATE_TERMS_CONFLICT" for r in done.reasons)
        # Verify dates were NOT silently altered
        with SessionLocal() as db:
            inv = db.query(Invoice).filter_by(id=done.invoice_id).first()
            assert str(inv.invoice_date) == "2026-11-30"
            assert str(inv.due_date) == "2029-01-19"
            assert inv.discount == Decimal("1130.00")
            assert len(inv.lines) == 2
    finally:
        pdf.unlink(missing_ok=True)


# ---------------------------------------------------------------------------
# 8. Scanned PDF Vision OCR: success, API failure, and malformed JSON
# ---------------------------------------------------------------------------
def test_scanned_pdf_vision_success_end_to_end():
    """Full 12-stage pipeline on image-only scanned PDF with Vision LLM succeeding."""
    vision_extracted = ExtractedInvoice(
        vendor_name="BLUESTONE LOGISTICS LLP",
        vendor_gstin="27AAJFB9012M1ZQ",
        invoice_number="BLL-1187",
        invoice_date="28/11/2026",
        due_date="28/12/2026",
        po_number=None,
        currency="Rs.",  # verify normalization to INR
        subtotal=72500.0,
        tax_total=11059.32,
        total=72500.0,
        tax_inclusive=True,
        line_items=[
            {"line_no": 1, "description": "Freight Delhi to Mumbai", "quantity": 1, "unit_price": 48000.0, "amount": 48000.0},
            {"line_no": 2, "description": "Warehousing, Nov 2026", "quantity": 350, "unit_price": 70.0, "amount": 24500.0},
        ],
    )
    pdf = SAMPLES_DIR / "05_bluestone_scanned_no_po.pdf"
    with patch("app.pipeline.stages.is_tesseract_available", return_value=False), \
         patch("app.pipeline.stages.is_llm_configured", return_value=True), \
         patch("app.pipeline.stages.extract_with_llm", return_value=(vision_extracted, None)):
        with SessionLocal() as db:
            run = create_run(db, pdf.name, source="sample", sample_id="scanned_implied_po")
        done = execute_run_sync(run.id, pdf, pdf.name, pace_ms=0)

    assert done.status == "completed"
    assert done.decision == "AUTO_APPROVED"
    with SessionLocal() as db:
        inv = db.query(Invoice).filter_by(id=done.invoice_id).first()
        assert inv.source_type == "vision"
        assert inv.extraction_method == "llm"
        assert inv.currency == "INR"
        assert inv.po_match_type == "inferred"
        assert inv.purchase_order.po_number == "PO-2026-011"
        assert inv.total == Decimal("72500.00")
        assert len(inv.lines) == 2


def test_scanned_pdf_vision_api_failure_reports_r09_and_none_extractor():
    """When Vision LLM returns 503 on a scanned PDF, Stage 3 must set extraction_method='none'
    and emit R09 EXTRACTION_FAILED (not R04 CRITICAL_MISSING or Extractor: RULES).
    """
    pdf = SAMPLES_DIR / "05_bluestone_scanned_no_po.pdf"
    err_msg = "Gemini HTTP 503 (UNAVAILABLE): High demand"
    with patch("app.pipeline.stages.is_tesseract_available", return_value=False), \
         patch("app.pipeline.stages.is_llm_configured", return_value=True), \
         patch("app.pipeline.stages.extract_with_llm", return_value=(None, err_msg)):
        with SessionLocal() as db:
            run = create_run(db, pdf.name, source="sample", sample_id="scanned_implied_po")
        done = execute_run_sync(run.id, pdf, pdf.name, pace_ms=0)

    assert done.status == "completed"
    assert done.decision == "NEEDS_REVIEW"
    rule_ids = {r["rule_id"] for r in done.reasons}
    codes = {r["code"] for r in done.reasons}
    assert "R09" in rule_ids
    assert "EXTRACTION_FAILED" in codes
    assert "R04" not in rule_ids  # must not blame vendor for an API outage

    with SessionLocal() as db:
        inv = db.query(Invoice).filter_by(id=done.invoice_id).first()
        assert inv.source_type == "vision"
        assert inv.extraction_method == "none"


def test_scanned_pdf_vision_malformed_json_handled_cleanly():
    """Malformed JSON returned by Gemini HTTP 200 must never crash the pipeline."""
    from unittest.mock import MagicMock
    from app.extractors.llm import extract_with_llm

    bad_resp = MagicMock()
    bad_resp.status_code = 200
    bad_resp.json.return_value = {
        "candidates": [{"content": {"parts": [{"text": "{not-valid-json"}]}}]
    }

    with patch("app.extractors.llm.is_llm_configured", return_value=True), \
         patch("app.extractors.llm.GEMINI_API_KEY", "dummy-test-key"), \
         patch("app.extractors.llm._candidate_models", return_value=["gemini-3.5-flash-lite"]), \
         patch("httpx.Client.post", return_value=bad_resp):
        ext, err = extract_with_llm(raw_text="", page_images_png=[b"\xff\xd8\xff\xe0fakejpeg"], db=None)
        assert ext is None
        assert err is not None
        assert "dummy-test-key" not in err


def test_human_rejection_reflected_in_runs_dashboard_and_audit():
    """Rejecting a NEEDS_REVIEW invoice must update final_status on /api/runs while
    preserving the original automated decision ('NEEDS_REVIEW') and leaving PO balance unchanged.
    """
    client = TestClient(app)
    samples = client.get("/api/samples").json()

    with patch("app.pipeline.stages.is_llm_configured", return_value=False), \
         patch("app.extractors.llm.is_llm_configured", return_value=False):
        run_ids = {}
        for sid in ("split_po_a", "split_po_b"):
            entry = next(s for s in samples if s["id"] == sid)
            pdf = SAMPLES_DIR / entry["file"]
            with SessionLocal() as db:
                run = create_run(db, entry["file"], source="sample", sample_id=sid)
            done = execute_run_sync(run.id, pdf, entry["file"], pace_ms=0)
            run_ids[sid] = done.id

    queue = client.get("/api/invoices", params={"status": "needs_review"}).json()
    assert len(queue) == 1
    inv_b_id = queue[0]["id"]

    resp = client.post(
        f"/api/invoices/{inv_b_id}/review",
        json={
            "action": "reject",
            "comment": "Exceeds remaining PO balance beyond 2% tolerance",
            "reviewer": "AP Analyst",
        },
    )
    assert resp.status_code == 200
    assert resp.json()["status"] == "rejected"
    assert resp.json()["decision"] == "NEEDS_REVIEW"

    # /api/runs and /api/runs/{id} expose final_status='rejected' while preserving decision='NEEDS_REVIEW'
    runs = client.get("/api/runs").json()
    run_b = next(r for r in runs if r["id"] == run_ids["split_po_b"])
    assert run_b["decision"] == "NEEDS_REVIEW"
    assert run_b["invoice_status"] == "rejected"
    assert run_b["final_status"] == "rejected"

    run_b_detail = client.get(f"/api/runs/{run_ids['split_po_b']}").json()
    assert run_b_detail["final_status"] == "rejected"
    assert run_b_detail["decision"] == "NEEDS_REVIEW"

    # Dashboard & Review Queue are 100% consistent
    assert client.get("/api/invoices", params={"status": "needs_review"}).json() == []
    stats = client.get("/api/analytics/summary").json()
    assert stats["open_exceptions"] == 0
    assert stats["rejected"] == 1

    # PO-2026-010 balance unchanged (only split_po_a ₹60,003.00 consumed)
    with SessionLocal() as db:
        po10 = db.query(PurchaseOrder).filter_by(po_number="PO-2026-010").first()
        invoiced, remaining = compute_po_balances(db, po10)
        assert invoiced == Decimal("60003.00")
        assert remaining == Decimal("39997.00")
        events = db.query(AuditEvent).filter_by(invoice_id=inv_b_id).order_by(AuditEvent.id.asc()).all()
        actions = [e.action for e in events]
        assert "system_needs_review" in actions
        assert "human_reject" in actions


# ---------------------------------------------------------------------------
# 9. Audit fixes regression tests (H-1, H-2, M-1, M-2, M-3, L-1)
# ---------------------------------------------------------------------------
def test_filename_propagation_and_audit_identity_when_invoice_number_missing():
    """H-1 & H-2: filename_original appears on /api/invoices, /api/invoices/{id},
    and /api/audit-events even when invoice_number is missing (Contoso sample).
    """
    client = TestClient(app)
    entry = next(s for s in client.get("/api/samples").json() if s["id"] == "missing_fields")
    pdf = SAMPLES_DIR / entry["file"]
    with SessionLocal() as db:
        run = create_run(db, entry["file"], source="sample", sample_id="missing_fields")
    done = execute_run_sync(run.id, pdf, entry["file"], pace_ms=0)

    # /api/invoices list & detail carry filename_original
    invs = client.get("/api/invoices").json()
    assert len(invs) == 1
    assert invs[0]["invoice_number"] is None
    assert invs[0]["filename_original"] == entry["file"]

    inv_detail = client.get(f"/api/invoices/{invs[0]['id']}").json()
    assert inv_detail["filename_original"] == entry["file"]

    # /api/audit-events carries invoice_id, vendor_name, AND filename_original
    events = client.get("/api/audit-events", params={"run_id": done.id}).json()
    assert len(events) >= 1
    ev = events[0]
    assert ev["invoice_id"] == invs[0]["id"]
    assert ev["invoice_number"] is None
    assert ev["vendor_name"] == "Contoso Stationers"
    assert ev["filename_original"] == entry["file"]


def test_sample_pdf_preview_fallback_when_upload_missing():
    """M-2: Sample runs still preview their PDF via bundled SAMPLES_DIR when ephemeral
    upload file_path is absent (e.g. after Render container restart).
    """
    client = TestClient(app)
    entry = next(s for s in client.get("/api/samples").json() if s["id"] == "happy_path")
    pdf = SAMPLES_DIR / entry["file"]
    with SessionLocal() as db:
        run = create_run(db, entry["file"], source="sample", sample_id="happy_path")
    done = execute_run_sync(run.id, pdf, entry["file"], pace_ms=0)

    # Simulate ephemeral container restart: point file_path to a non-existent upload path
    with SessionLocal() as db:
        r = db.query(ProcessingRun).filter_by(id=done.id).first()
        r.file_path = "/tmp/nonexistent_ephemeral_upload.pdf"
        db.commit()

    run_json = client.get(f"/api/runs/{done.id}").json()
    assert run_json["has_file"] is True

    file_resp = client.get(f"/api/runs/{done.id}/file")
    assert file_resp.status_code == 200
    assert file_resp.headers["content-type"].startswith("application/pdf")
    assert file_resp.content.startswith(b"%PDF")


def test_demo_reset_fails_closed_without_demo_key():
    """M-3: /api/admin/reset-demo must fail closed (403) when DEMO_KEY is unset or wrong,
    and succeed (200) only when DEMO_KEY is configured and matches X-Demo-Key header.
    """
    client = TestClient(app)

    # Unset DEMO_KEY -> fail closed (403) and health reports reset_enabled=False
    with patch("app.routers.reference.DEMO_MODE", True), patch("app.routers.reference.DEMO_KEY", ""):
        assert client.get("/api/health").json()["reset_enabled"] is False
        r_no_cfg = client.post("/api/admin/reset-demo", headers={"X-Demo-Key": "anything"})
        assert r_no_cfg.status_code == 403

    # Configured DEMO_KEY -> wrong/missing header returns 403; matching header returns 200
    with patch("app.routers.reference.DEMO_MODE", True), patch("app.routers.reference.DEMO_KEY", "secret-demo-token"):
        assert client.get("/api/health").json()["reset_enabled"] is True
        assert client.post("/api/admin/reset-demo").status_code == 403
        assert client.post("/api/admin/reset-demo", headers={"X-Demo-Key": "wrong"}).status_code == 403
        ok = client.post("/api/admin/reset-demo", headers={"X-Demo-Key": "secret-demo-token"})
        assert ok.status_code == 200


def test_analytics_auto_approval_rate_strictly_run_based():
    """M-1: Auto-approval rate is strictly auto_approved_runs / completed_runs
    and does NOT count human-approved invoices as auto-approved.
    """
    client = TestClient(app)
    samples = client.get("/api/samples").json()

    with patch("app.pipeline.stages.is_llm_configured", return_value=False), \
         patch("app.extractors.llm.is_llm_configured", return_value=False):
        for sid in ("split_po_a", "split_po_b"):
            entry = next(s for s in samples if s["id"] == sid)
            pdf = SAMPLES_DIR / entry["file"]
            with SessionLocal() as db:
                run = create_run(db, entry["file"], source="sample", sample_id=sid)
            execute_run_sync(run.id, pdf, entry["file"], pace_ms=0)

    # Approve split_po_b manually
    q = client.get("/api/invoices", params={"status": "needs_review"}).json()
    assert len(q) == 1
    assert client.post(
        f"/api/invoices/{q[0]['id']}/review",
        json={"action": "approve", "comment": "Approved by finance lead", "reviewer": "Lead"},
    ).status_code == 200

    stats = client.get("/api/analytics/summary").json()
    assert stats["total_runs"] == 2
    assert stats["auto_approved"] == 1
    assert stats["needs_review_historical_runs"] == 1
    assert stats["rejected_runs"] == 0
    assert stats["auto_approval_rate"] == 50.0  # 1/2, NOT 100% despite human approval
    assert stats["human_approved"] == 1
    assert stats["open_exceptions"] == 0


def test_spa_path_traversal_guard():
    """L-1: Attempting path traversal against SPA fallback must not escape FRONTEND_DIST."""
    client = TestClient(app)
    resp = client.get("/..%2F..%2Fbackend/requirements.txt")
    # Either returns 200 SPA index.html (never requirements.txt contents) or 404
    assert "fastapi>=" not in resp.text


def test_reset_demo_data_atomic_preserves_schema_and_rolls_back_on_failure():
    """Verify reset_demo_data() preserves schema/tables, reseeds all 5 vendors & 6 POs,
    and rolls back completely if seeding fails mid-transaction (never leaves DB half-empty).
    """
    from sqlalchemy import inspect

    client = TestClient(app)
    entry = next(s for s in client.get("/api/samples").json() if s["id"] == "happy_path")
    pdf = SAMPLES_DIR / entry["file"]
    with SessionLocal() as db:
        run = create_run(db, entry["file"], source="sample", sample_id="happy_path")
    execute_run_sync(run.id, pdf, entry["file"], pace_ms=0)

    tables_before = sorted(inspect(engine).get_table_names())

    # 1. Simulate a failure inside seed() during reset_demo_data() -> full rollback preserves data
    with patch("app.seed.seed", side_effect=RuntimeError("simulated seed failure")):
        with pytest.raises(RuntimeError, match="simulated seed failure"):
            reset_demo_data()

    with SessionLocal() as db:
        assert db.query(Vendor).count() == 5
        assert db.query(PurchaseOrder).count() == 6
        assert db.query(ProcessingRun).count() == 1
        assert db.query(Invoice).count() == 1

    # 2. Normal reset_demo_data() clears runs/invoices, preserves all tables, reseeds 5 vendors & 6 POs
    reset_demo_data()

    assert sorted(inspect(engine).get_table_names()) == tables_before
    with SessionLocal() as db:
        assert db.query(Vendor).count() == 5
        assert db.query(PurchaseOrder).count() == 6
        assert db.query(ProcessingRun).count() == 0
        assert db.query(Invoice).count() == 0


# ---------------------------------------------------------------------------
# 10. Tigris Object Storage abstraction, streaming, 503 vs 404, and legacy R2
# ---------------------------------------------------------------------------
class _FakeS3Body:
    def __init__(self, data: bytes):
        self._data = data
        self.closed = False

    def iter_chunks(self, chunk_size: int = 65536):
        for i in range(0, len(self._data), chunk_size):
            yield self._data[i : i + chunk_size]

    def close(self):
        self.closed = True


class _FakeS3ClientError(Exception):
    def __init__(self, code: str, status: int):
        super().__init__(code)
        self.response = {"Error": {"Code": code}, "ResponseMetadata": {"HTTPStatusCode": status}}


class _FakeTigrisClient:
    def __init__(self):
        self.objects = {}
        self.put_calls = 0
        self.get_calls = 0

    def head_object(self, Bucket, Key):
        if Key not in self.objects:
            raise _FakeS3ClientError("404", 404)
        return {"ContentLength": len(self.objects[Key])}

    def put_object(self, Bucket, Key, Body, ContentType="application/pdf"):
        self.put_calls += 1
        self.objects[Key] = Body

    def get_object(self, Bucket, Key):
        self.get_calls += 1
        if Key not in self.objects:
            raise _FakeS3ClientError("NoSuchKey", 404)
        data = self.objects[Key]
        return {"Body": _FakeS3Body(data), "ContentLength": len(data)}


def test_tigris_storage_upload_dedup_and_streaming_retrieval():
    """Tigris upload stores tigris://invoices/<sha256>.pdf, skips redundant put_object
    on duplicates, and streams PDF bytes with Content-Length through GET /api/runs/{id}/file
    even when the local disk copy is absent.
    """
    client = TestClient(app)
    fake_tigris = _FakeTigrisClient()
    pdf = SAMPLES_DIR / "01_northwind_INV-2026-0042.pdf"
    pdf_bytes = pdf.read_bytes()

    with patch("app.storage.TIGRIS_ENABLED", True), \
         patch("app.storage.TIGRIS_BUCKET", "invoiceiq-documents"), \
         patch("app.storage._get_tigris_client", return_value=fake_tigris), \
         patch("app.routers.reference.is_tigris_configured", return_value=True), \
         patch("app.routers.runs.is_tigris_configured", return_value=True):

        health = client.get("/api/health").json()
        assert health["storage_backend"] == "tigris"

        with SessionLocal() as db:
            run = create_run(db, "northwind_upload.pdf", source="upload")
        done = execute_run_sync(run.id, pdf, "northwind_upload.pdf", pace_ms=0)
        assert done.decision == "AUTO_APPROVED"
        assert done.file_path.startswith("tigris://invoices/")
        assert fake_tigris.put_calls == 1

        # Duplicate upload detection: head_object skips redundant put_object
        from app.storage import put_pdf
        ref2, backend2, warn2 = put_pdf(done.file_sha256, pdf_bytes)
        assert ref2 == done.file_path
        assert backend2 == "tigris"
        assert warn2 is None
        assert fake_tigris.put_calls == 1

        # Remove local cached copy to prove streaming comes from Tigris
        from app.config import UPLOAD_DIR
        local_copy = UPLOAD_DIR / f"{done.file_sha256}.pdf"
        local_copy.unlink(missing_ok=True)

        resp = client.get(f"/api/runs/{done.id}/file")
        assert resp.status_code == 200
        assert resp.headers["content-type"].startswith("application/pdf")
        assert resp.headers.get("content-length") == str(len(pdf_bytes))
        assert resp.content == pdf_bytes


def test_tigris_retrieval_returns_503_on_outage_and_404_on_missing():
    """Temporary Tigris connectivity failure returns HTTP 503; missing object returns HTTP 404."""
    client = TestClient(app)
    with SessionLocal() as db:
        r = ProcessingRun(
            filename_original="uploaded.pdf",
            source="upload",
            status="completed",
            file_sha256="deadbeef" * 8,
            file_path="tigris://invoices/" + ("deadbeef" * 8) + ".pdf",
        )
        db.add(r)
        db.commit()
        run_id = r.id

    # 1. Transient outage -> HTTP 503
    class _BrokenTigris:
        def get_object(self, Bucket, Key):
            raise ConnectionError("Tigris endpoint unreachable")

    with patch("app.storage.TIGRIS_ENABLED", True), \
         patch("app.storage.TIGRIS_BUCKET", "invoiceiq-documents"), \
         patch("app.storage._get_tigris_client", return_value=_BrokenTigris()), \
         patch("app.routers.runs.is_tigris_configured", return_value=True):
        resp_503 = client.get(f"/api/runs/{run_id}/file")
        assert resp_503.status_code == 503

    # 2. Genuinely missing object (NoSuchKey) -> HTTP 404
    empty_tigris = _FakeTigrisClient()
    with patch("app.storage.TIGRIS_ENABLED", True), \
         patch("app.storage.TIGRIS_BUCKET", "invoiceiq-documents"), \
         patch("app.storage._get_tigris_client", return_value=empty_tigris), \
         patch("app.routers.runs.is_tigris_configured", return_value=True):
        resp_404 = client.get(f"/api/runs/{run_id}/file")
        assert resp_404.status_code == 404


def test_tigris_upload_failure_falls_back_to_local_storage_without_leaking_secrets():
    """If Tigris fails during stage_intake, pipeline falls back to local storage and never leaks secrets."""
    pdf = SAMPLES_DIR / "01_northwind_INV-2026-0042.pdf"

    class _FailingPutTigris:
        def head_object(self, Bucket, Key):
            raise ConnectionError("timeout")

    with patch("app.storage.TIGRIS_ENABLED", True), \
         patch("app.storage.TIGRIS_BUCKET", "secret-tigris-bucket"), \
         patch("app.storage.TIGRIS_ACCESS_KEY_ID", "tid_super_secret_access"), \
         patch("app.storage.TIGRIS_SECRET_ACCESS_KEY", "tsec_super_secret_key"), \
         patch("app.storage.TIGRIS_ENDPOINT_URL", "https://secret.tigris.example"), \
         patch("app.storage._get_tigris_client", return_value=_FailingPutTigris()):
        with SessionLocal() as db:
            run = create_run(db, "fallback_test.pdf", source="upload")
        done = execute_run_sync(run.id, pdf, "fallback_test.pdf", pace_ms=0)

    assert done.status == "completed"
    assert done.decision == "AUTO_APPROVED"
    assert not done.file_path.startswith("tigris://")
    assert Path(done.file_path).is_file()

    from app.models import RunStep
    with SessionLocal() as db:
        intake_step = db.query(RunStep).filter_by(run_id=done.id, stage_key="intake").first()
        serialized = json.dumps(intake_step.details)
        assert "tid_super_secret_access" not in serialized
        assert "tsec_super_secret_key" not in serialized
        assert "secret-tigris-bucket" not in serialized
        assert "secret.tigris.example" not in serialized
        assert intake_step.details["storage_backend"] == "local"


def test_tigris_initial_chunk_read_failure_closes_body_and_returns_503():
    """If get_object() succeeds but reading the first chunk fails, open_tigris_stream() closes
    the body and raises StorageUnavailableError, and GET /api/runs/{id}/file returns HTTP 503.
    """
    client = TestClient(app)
    with SessionLocal() as db:
        r = ProcessingRun(
            filename_original="stream_fail.pdf",
            source="upload",
            status="completed",
            file_sha256="cafebabe" * 8,
            file_path="tigris://invoices/" + ("cafebabe" * 8) + ".pdf",
        )
        db.add(r)
        db.commit()
        run_id = r.id

    class _FailFirstChunkBody:
        def __init__(self):
            self.closed = False

        def iter_chunks(self, chunk_size: int = 65536):
            raise TimeoutError("read timeout on first chunk")
            yield b""  # pragma: no cover

        def close(self):
            self.closed = True

    body = _FailFirstChunkBody()

    class _TigrisClient:
        def get_object(self, Bucket, Key):
            return {"Body": body, "ContentLength": 1024}

    with patch("app.storage.TIGRIS_ENABLED", True), \
         patch("app.storage.TIGRIS_BUCKET", "invoiceiq-documents"), \
         patch("app.storage._get_tigris_client", return_value=_TigrisClient()), \
         patch("app.routers.runs.is_tigris_configured", return_value=True):
        resp = client.get(f"/api/runs/{run_id}/file")
        assert resp.status_code == 503
        assert body.closed is True


def test_tigris_mid_stream_read_failure_raises_storage_unavailable_and_closes_body():
    """If reading fails after chunk 1 has been yielded, the generator converts the error
    to StorageUnavailableError (aborting the incomplete response safely) and closes the body.
    """
    from app.storage import StorageUnavailableError, open_tigris_stream

    class _MidStreamFailBody:
        def __init__(self):
            self.closed = False

        def iter_chunks(self, chunk_size: int = 65536):
            yield b"%PDF-1.7 first chunk"
            raise ConnectionError("connection reset mid-stream")

        def close(self):
            self.closed = True

    body = _MidStreamFailBody()

    class _TigrisClient:
        def get_object(self, Bucket, Key):
            return {"Body": body, "ContentLength": 4096}

    with patch("app.storage.TIGRIS_ENABLED", True), \
         patch("app.storage.TIGRIS_BUCKET", "invoiceiq-documents"), \
         patch("app.storage._get_tigris_client", return_value=_TigrisClient()):
        stream, length = open_tigris_stream("tigris://invoices/sample.pdf")
        assert length == 4096
        assert next(stream) == b"%PDF-1.7 first chunk"
        with pytest.raises(StorageUnavailableError):
            next(stream)
        assert body.closed is True


def test_legacy_r2_refs_not_queried_against_tigris_and_local_refs_compatible():
    """Legacy r2:// records must NEVER be queried against Tigris and must return a clear
    controlled HTTP 503 when no local/sample copy exists. Existing local file paths still work.
    """
    client = TestClient(app)
    fake_tigris = _FakeTigrisClient()
    local_pdf = SAMPLES_DIR / "01_northwind_INV-2026-0042.pdf"

    with SessionLocal() as db:
        legacy_r2_run = ProcessingRun(
            filename_original="old_r2.pdf",
            source="upload",
            status="completed",
            file_sha256="11112222" * 8,
            file_path="r2://invoices/" + ("11112222" * 8) + ".pdf",
        )
        legacy_local_run = ProcessingRun(
            filename_original="old_local.pdf",
            source="upload",
            status="completed",
            file_sha256="33334444" * 8,
            file_path=str(local_pdf),
        )
        db.add_all([legacy_r2_run, legacy_local_run])
        db.commit()
        r2_id, local_id = legacy_r2_run.id, legacy_local_run.id

    with patch("app.storage.TIGRIS_ENABLED", True), \
         patch("app.storage.TIGRIS_BUCKET", "invoiceiq-documents"), \
         patch("app.storage._get_tigris_client", return_value=fake_tigris), \
         patch("app.routers.runs.is_tigris_configured", return_value=True):
        # Legacy r2:// must NOT hit Tigris and must return controlled 503
        r2_resp = client.get(f"/api/runs/{r2_id}/file")
        assert r2_resp.status_code == 503
        assert "legacy" in r2_resp.json()["error"]["message"].lower()
        assert fake_tigris.get_calls == 0

        # Existing local file_path remains 100% compatible even when Tigris is enabled
        local_resp = client.get(f"/api/runs/{local_id}/file")
        assert local_resp.status_code == 200
        assert local_resp.content.startswith(b"%PDF")
        assert fake_tigris.get_calls == 0


