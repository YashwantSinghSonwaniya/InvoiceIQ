"""End-to-end automated test suite for InvoiceIQ (rules, pipeline, API, SSE, state machine)."""
from __future__ import annotations

import json
import tempfile
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from app.database import SessionLocal
from app.extractors.schema import ExtractedInvoice
from app.main import app
from app.models import AuditEvent, PurchaseOrder
from app.normalize import (
    is_valid_gstin,
    normalize_company,
    normalize_invoice_number,
    parse_date,
    to_money,
)
from app.pipeline.orchestrator import create_run, execute_run_sync
from app.seed import reset_database
from app.services.invoice_state import compute_po_balances

SAMPLES_DIR = Path(__file__).resolve().parent.parent / "samples"


@pytest.fixture(autouse=True)
def clean_db():
    reset_database()
    yield


# ---------------------------------------------------------------------------
# 1. Normalization unit tests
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


# ---------------------------------------------------------------------------
# 2. Full manifest pipeline tests (offline deterministic mode)
# ---------------------------------------------------------------------------
def test_all_demo_scenarios_deterministic():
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
        assert results["duplicate_reformatted"].decision == "REJECTED"
        assert results["split_po_a"].decision == "AUTO_APPROVED"
        assert results["split_po_b"].decision == "NEEDS_REVIEW"
        assert results["unapproved_vendor"].decision == "REJECTED"
        assert results["missing_fields"].decision == "NEEDS_REVIEW"
        # Scanned PDF: without Tesseract/LLM it safely routes to NEEDS_REVIEW (R09) rather than crashing or mis-rejecting
        assert results["scanned_implied_po"].decision in ("AUTO_APPROVED", "NEEDS_REVIEW")

        # Verify PO-2026-010 balance reflects split_po_a (₹60,003) and NOT split_po_b (held in review)
        with SessionLocal() as db:
            po = db.query(PurchaseOrder).filter_by(po_number="PO-2026-010").first()
            invoiced, remaining = compute_po_balances(db, po)
            assert invoiced == Decimal("60003.00")
            assert remaining == Decimal("39997.00")
            assert po.status == "partially_invoiced"


# ---------------------------------------------------------------------------
# 3. Invalid / corrupt file rejection (R01)
# ---------------------------------------------------------------------------
def test_non_pdf_rejected_cleanly():
    with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as f:
        f.write(b"this is plain text pretending to be a pdf")
        fake_path = Path(f.name)

    try:
        with SessionLocal() as db:
            run = create_run(db, "fake.pdf", source="upload")
        done = execute_run_sync(run.id, fake_path, "fake.pdf", pace_ms=0)
        assert done.status == "completed"
        assert done.decision == "REJECTED"
        assert any(r["rule_id"] == "R01" for r in done.reasons)
    finally:
        fake_path.unlink(missing_ok=True)


# ---------------------------------------------------------------------------
# 4. AI grounding guardrail: hallucinated LLM total triggers R09 -> NEEDS_REVIEW
# ---------------------------------------------------------------------------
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
        rule_ids = {r["rule_id"] for r in done.reasons}
        assert "R09" in rule_ids


# ---------------------------------------------------------------------------
# 5. API, SSE streaming, human review state machine & soft archive
# ---------------------------------------------------------------------------
def test_api_end_to_end_and_sse():
    client = TestClient(app)

    # Health & samples
    h = client.get("/api/health")
    assert h.status_code == 200
    assert h.json()["status"] == "ok"
    assert h.json()["vendors"] >= 5

    samples = client.get("/api/samples").json()
    assert len(samples) == 8

    # Run split_po_a then split_po_b synchronously to test review state machine
    with patch("app.pipeline.stages.is_llm_configured", return_value=False), \
         patch("app.extractors.llm.is_llm_configured", return_value=False):
        for sid in ("split_po_a", "split_po_b"):
            entry = next(s for s in samples if s["id"] == sid)
            pdf = SAMPLES_DIR / entry["file"]
            with SessionLocal() as db:
                run = create_run(db, entry["file"], source="sample", sample_id=sid)
            execute_run_sync(run.id, pdf, entry["file"], pace_ms=0)

    # Inspect SSE replay on the completed run
    runs = client.get("/api/runs").json()
    assert len(runs) == 2
    latest_run_id = runs[0]["id"]

    with client.stream("GET", f"/api/runs/{latest_run_id}/events") as resp:
        assert resp.status_code == 200
        body = "".join(resp.iter_text())
        assert "event: step" in body
        assert "event: done" in body

    # Find the NEEDS_REVIEW invoice (split_po_b)
    review_queue = client.get("/api/invoices", params={"status": "needs_review"}).json()
    assert len(review_queue) == 1
    inv_id = review_queue[0]["id"]

    # Missing comment -> 422
    bad = client.post(f"/api/invoices/{inv_id}/review", json={"action": "approve", "comment": ""})
    assert bad.status_code == 422

    # Valid approval -> 200
    ok = client.post(
        f"/api/invoices/{inv_id}/review",
        json={"action": "approve", "comment": "Approved by finance controller for Q4 restock", "reviewer": "Priya"},
    )
    assert ok.status_code == 200
    assert ok.json()["status"] == "approved"

    # Re-reviewing an already approved invoice -> 409 (state machine enforced!)
    again = client.post(
        f"/api/invoices/{inv_id}/review",
        json={"action": "reject", "comment": "Trying to flip status"},
    )
    assert again.status_code == 409

    # Soft archive preserves audit trail
    arch = client.post(f"/api/invoices/{inv_id}/archive")
    assert arch.status_code == 200
    with SessionLocal() as db:
        events = db.query(AuditEvent).filter_by(invoice_id=inv_id).all()
        assert len(events) >= 3  # system_needs_review + human_approve + invoice_archived

    # Analytics summary works
    stats = client.get("/api/analytics/summary").json()
    assert stats["total_runs"] == 2
    assert stats["auto_approved"] == 1
    assert stats["needs_review"] == 1
