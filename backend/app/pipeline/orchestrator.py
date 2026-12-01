"""Pipeline orchestrator: executes all 12 stages in a background thread,
persisting every RunStep to the database in real time so SSE streams and replay
reflect exact backend execution. Concurrency-safe PO balance checks prevent
simultaneous split invoices from double-consuming the same PO balance.
"""
from __future__ import annotations

import logging
import threading
import time
from decimal import Decimal
from pathlib import Path
from typing import Callable, Optional

from sqlalchemy.orm import Session

from app.config import STAGE_MIN_VISIBLE_MS, TOLERANCE_ABS, TOLERANCE_PCT
from app.database import SessionLocal
from app.models import (
    AuditEvent,
    Invoice,
    InvoiceLine,
    ProcessingRun,
    PurchaseOrder,
    RunStep,
    utcnow,
)
from app.normalize import CENT, money_str, to_money
from app.pipeline.decision import evaluate_decision
from app.pipeline.stages import (
    stage_decision,
    stage_duplicate,
    stage_extract,
    stage_intake,
    stage_normalize,
    stage_po_identify,
    stage_po_match,
    stage_risk,
    stage_text_layer,
    stage_validate,
    stage_vendor,
)
from app.pipeline.types import PipelineContext, STAGE_CATALOG, StageResult
from app.services.invoice_state import (
    compute_po_balances,
    lock_po_row,
    po_lock,
    refresh_po_status,
)

log = logging.getLogger(__name__)

_DECISION_TO_STATUS = {
    "AUTO_APPROVED": "auto_approved",
    "NEEDS_REVIEW": "needs_review",
    "REJECTED": "rejected",
}


def _reverify_po_balance_under_lock(ctx: PipelineContext, db: Session, po: PurchaseOrder) -> None:
    """Re-verify PO remaining balance inside the PO lock right before persisting an
    AUTO_APPROVED invoice. Prevents two concurrent split invoices from both seeing
    the same stale remaining balance and over-consuming the PO.
    """
    if ctx.decision != "AUTO_APPROVED":
        return

    inv_total = ctx.normalized.total or Decimal("0.00")
    invoiced_now, remaining_now = compute_po_balances(db, po)
    tol_pct = Decimal(str(po.tolerance_pct)) if po.tolerance_pct is not None else TOLERANCE_PCT
    tol_abs = Decimal(str(po.tolerance_abs)) if po.tolerance_abs is not None else TOLERANCE_ABS

    overage = (inv_total - remaining_now).quantize(CENT)
    allowed_overage = min((remaining_now * tol_pct / Decimal("100")).quantize(CENT), tol_abs)

    if po.status in ("closed", "fully_invoiced") or overage > allowed_overage:
        var_pct = float((overage / remaining_now * Decimal("100")).quantize(CENT)) if remaining_now > 0 else 100.0
        msg = (
            f"Concurrent PO balance update: invoice {money_str(inv_total)} exceeds current remaining "
            f"balance {money_str(remaining_now)} on {po.po_number} by {money_str(overage)} "
            f"({var_pct:+.1f}%, tolerance {float(tol_pct):.1f}% capped at {money_str(tol_abs)}). "
            f"Routed to human review."
        )
        ctx.add_finding("R08", "fail", "OVER_TOLERANCE", msg, {
            "po_number": po.po_number,
            "invoiced_before": str(invoiced_now),
            "remaining_before": str(remaining_now),
            "invoice_amount": str(inv_total),
            "concurrent_recheck": True,
        })
        decision, headline, explanation, fired = evaluate_decision(ctx)
        ctx.decision = decision
        ctx.headline = headline
        ctx.explanation = explanation
        ctx.fired_rules = fired


def _stage_persist(ctx: PipelineContext, db: Session) -> StageResult:
    norm = ctx.normalized
    vendor_id = ctx.vendor_match.get("vendor_id") if ctx.vendor_match and ctx.vendor_match.get("matched") else None
    po_id = ctx.po_match.get("po_id") if ctx.po_match and ctx.po_match.get("matched") else None
    po_match_type = ctx.po_match.get("match_type") if ctx.po_match else "none"

    is_dup = ctx.duplicate_exact is not None
    dup_of = ctx.duplicate_exact.get("original_invoice_id") if ctx.duplicate_exact else None

    with po_lock(po_id):
        po = lock_po_row(db, po_id) if po_id else None
        if po is not None:
            _reverify_po_balance_under_lock(ctx, db, po)

        status = _DECISION_TO_STATUS.get(ctx.decision, "needs_review")

        invoice = Invoice(
            run_id=ctx.run_id,
            vendor_id=vendor_id,
            vendor_name_raw=norm.vendor_name,
            vendor_gstin=norm.vendor_gstin,
            invoice_number=norm.invoice_number,
            invoice_number_norm=norm.invoice_number_norm,
            invoice_date=norm.invoice_date,
            due_date=norm.due_date,
            currency=norm.currency,
            subtotal=norm.subtotal,
            discount=norm.discount,
            tax_total=norm.tax_total,
            cgst=norm.cgst,
            sgst=norm.sgst,
            igst=norm.igst,
            round_off=norm.round_off,
            total=norm.total,
            tax_inclusive=norm.tax_inclusive,
            po_number_raw=norm.po_number,
            po_id=po_id,
            po_match_type=po_match_type,
            file_sha256=ctx.file_sha256,
            source_type=ctx.source_type,
            extraction_method=ctx.extraction_method,
            decision=ctx.decision,
            status=status,
            is_duplicate=is_dup,
            duplicate_of_id=dup_of,
        )
        db.add(invoice)
        db.flush()

        for li in norm.line_items:
            db.add(
                InvoiceLine(
                    invoice_id=invoice.id,
                    line_no=li.get("line_no", 1),
                    description=li.get("description", ""),
                    quantity=Decimal(str(li["quantity"])) if li.get("quantity") is not None else None,
                    unit_price=to_money(li.get("unit_price")),
                    amount=to_money(li.get("amount")),
                )
            )

        if po is not None and status == "auto_approved":
            refresh_po_status(db, po)

        db.add(
            AuditEvent(
                run_id=ctx.run_id,
                invoice_id=invoice.id,
                actor="system",
                action=f"system_{status}",
                from_status="processing",
                to_status=status,
                details={
                    "decision": ctx.decision,
                    "headline": ctx.headline,
                    "invoice_number": norm.invoice_number,
                    "vendor": norm.vendor_name,
                    "total": str(norm.total) if norm.total is not None else None,
                    "po_number": ctx.po_match.get("po_number") if ctx.po_match else None,
                },
            )
        )
        db.commit()
        ctx.invoice_id = invoice.id

    return StageResult(
        "passed",
        f"Saved Invoice #{invoice.id} ({status}) and appended audit event",
        details={"invoice_id": invoice.id, "status": status},
    )


STAGE_HANDLERS: dict[str, Callable[[PipelineContext, Session], StageResult]] = {
    "intake": stage_intake,
    "text_layer": stage_text_layer,
    "extract": stage_extract,
    "normalize": stage_normalize,
    "validate": stage_validate,
    "duplicate": stage_duplicate,
    "vendor": stage_vendor,
    "po_identify": stage_po_identify,
    "po_match": stage_po_match,
    "risk": stage_risk,
    "decision": stage_decision,
    "persist": _stage_persist,
}


def create_run(
    db: Session,
    filename_original: str,
    source: str = "upload",
    sample_id: Optional[str] = None,
) -> ProcessingRun:
    run = ProcessingRun(
        filename_original=filename_original,
        source=source,
        sample_id=sample_id,
        status="queued",
    )
    db.add(run)
    db.flush()
    for seq, (key, label) in enumerate(STAGE_CATALOG, 1):
        db.add(
            RunStep(
                run_id=run.id,
                seq=seq,
                stage_key=key,
                label=label,
                status="pending",
            )
        )
    db.commit()
    db.refresh(run)
    return run


def execute_run_sync(
    run_id: str,
    incoming_path: Path,
    filename_original: str,
    pace_ms: Optional[int] = None,
) -> ProcessingRun:
    """Execute the full pipeline synchronously (used by both background threads and tests)."""
    min_visible = STAGE_MIN_VISIBLE_MS if pace_ms is None else pace_ms
    ctx = PipelineContext(
        run_id=run_id,
        filename_original=filename_original,
        incoming_path=incoming_path,
    )

    t_run_start = time.perf_counter()
    with SessionLocal() as db:
        run = db.query(ProcessingRun).filter(ProcessingRun.id == run_id).first()
        if not run:
            raise ValueError(f"Run {run_id} not found")
        run.status = "running"
        run.started_at = utcnow()
        db.commit()

        steps = (
            db.query(RunStep)
            .filter(RunStep.run_id == run_id)
            .order_by(RunStep.seq.asc())
            .all()
        )
        step_by_key = {s.stage_key: s for s in steps}

        short_circuit = False
        try:
            for key, _label in STAGE_CATALOG:
                step = step_by_key[key]

                if short_circuit and key not in ("risk", "decision", "persist"):
                    step.status = "skipped"
                    step.summary = "Skipped due to earlier blocking rule"
                    step.duration_ms = 0
                    db.commit()
                    continue

                step.status = "running"
                step.started_at = utcnow()
                db.commit()

                t0 = time.perf_counter()
                try:
                    result = STAGE_HANDLERS[key](ctx, db)
                except Exception as exc:
                    db.rollback()
                    log.exception("Stage %s crashed on run %s", key, run_id)
                    ctx.add_finding(
                        "R09",
                        "fail",
                        "STAGE_ERROR",
                        f"Internal error during {key}: {type(exc).__name__}. Routed to human review.",
                    )
                    result = StageResult(
                        "failed",
                        f"Unexpected error in {key}",
                        details={"error": type(exc).__name__},
                    )
                elapsed_ms = int((time.perf_counter() - t0) * 1000)

                if min_visible > 0 and elapsed_ms < min_visible:
                    time.sleep((min_visible - elapsed_ms) / 1000.0)

                step.status = result.status
                step.summary = result.summary
                step.details = result.details
                step.duration_ms = elapsed_ms

                if key == "intake" and ctx.file_sha256:
                    run.file_sha256 = ctx.file_sha256
                    run.file_path = ctx.stored_ref or (str(ctx.stored_path) if ctx.stored_path else None)

                db.commit()

                if result.terminal:
                    short_circuit = True

            run.status = "completed"
            run.decision = ctx.decision
            run.headline = ctx.headline
            run.explanation = ctx.explanation
            run.reasons = ctx.fired_rules
            run.invoice_id = ctx.invoice_id
            run.finished_at = utcnow()
            run.duration_ms = int((time.perf_counter() - t_run_start) * 1000)
            db.commit()
            db.refresh(run)
            return run
        except Exception as exc:
            db.rollback()
            log.exception("Fatal orchestrator failure on run %s", run_id)
            decision, headline, explanation, fired = evaluate_decision(ctx)
            run = db.query(ProcessingRun).filter(ProcessingRun.id == run_id).first()
            if run:
                run.status = "failed"
                run.decision = decision or "NEEDS_REVIEW"
                run.headline = headline or "Processing Failed — Needs Review"
                run.explanation = explanation or f"Unexpected error ({type(exc).__name__})."
                run.reasons = fired
                run.finished_at = utcnow()
                run.duration_ms = int((time.perf_counter() - t_run_start) * 1000)
                db.commit()
                db.refresh(run)
            return run
        finally:
            try:
                if incoming_path.parent.name == "incoming" and incoming_path.exists():
                    incoming_path.unlink()
            except OSError:
                pass


def launch_run_async(run_id: str, incoming_path: Path, filename_original: str) -> None:
    t = threading.Thread(
        target=execute_run_sync,
        args=(run_id, incoming_path, filename_original),
        daemon=True,
        name=f"run-{run_id[:8]}",
    )
    t.start()
