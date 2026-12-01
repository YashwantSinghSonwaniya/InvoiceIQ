"""Deterministic state transitions and concurrency-safe PO balance calculations."""
from __future__ import annotations

import threading
from contextlib import contextmanager
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Dict, Optional, Tuple

from fastapi import HTTPException
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.models import AuditEvent, Invoice, PurchaseOrder, utcnow
from app.normalize import CENT

ALLOWED_REVIEW_TRANSITIONS = {
    "needs_review": {"approve": "approved", "reject": "rejected"},
}

# Process-local per-PO locks protect SQLite concurrent threads (SQLite has no SELECT ... FOR UPDATE).
_PO_LOCKS_GUARD = threading.Lock()
_PO_LOCKS: Dict[int, threading.Lock] = {}
_INVOICE_LOCKS: Dict[int, threading.Lock] = {}


@contextmanager
def po_lock(po_id: Optional[int]):
    if po_id is None:
        yield
        return
    with _PO_LOCKS_GUARD:
        lock = _PO_LOCKS.setdefault(po_id, threading.Lock())
    with lock:
        yield


@contextmanager
def invoice_lock(invoice_id: int):
    with _PO_LOCKS_GUARD:
        lock = _INVOICE_LOCKS.setdefault(invoice_id, threading.Lock())
    with lock:
        yield


def _is_postgres_session(db: Session) -> bool:
    bind = db.get_bind()
    return bool(bind is not None and bind.dialect.name == "postgresql")


def lock_po_row(db: Session, po_id: int) -> Optional[PurchaseOrder]:
    """Fetch a PurchaseOrder row with SELECT ... FOR UPDATE on PostgreSQL."""
    q = db.query(PurchaseOrder).filter(PurchaseOrder.id == po_id)
    if _is_postgres_session(db):
        q = q.with_for_update()
    return q.first()


def compute_po_balances(db: Session, po: PurchaseOrder) -> Tuple[Decimal, Decimal]:
    """Return (invoiced_to_date, remaining_balance) for a PO.
    Only non-archived, non-duplicate approved / auto-approved invoices consume PO balance.
    Remaining balance is floored at Decimal('0.00').
    """
    total = (
        db.query(func.coalesce(func.sum(Invoice.total), 0))
        .filter(
            Invoice.po_id == po.id,
            Invoice.is_archived == False,  # noqa: E712
            Invoice.is_duplicate == False,  # noqa: E712
            Invoice.status.in_(["auto_approved", "approved"]),
        )
        .scalar()
    )
    invoiced = Decimal(str(total or 0)).quantize(CENT, ROUND_HALF_UP)
    po_amt = Decimal(str(po.amount)).quantize(CENT, ROUND_HALF_UP)
    remaining = max(Decimal("0.00"), (po_amt - invoiced).quantize(CENT, ROUND_HALF_UP))
    return invoiced, remaining


def compute_po_metrics(db: Session, po: PurchaseOrder) -> Dict[str, Any]:
    """Decimal-accurate PO utilisation metrics including approved over-tolerance overage."""
    invoiced, remaining = compute_po_balances(db, po)
    po_amt = Decimal(str(po.amount)).quantize(CENT, ROUND_HALF_UP)
    overage = max(Decimal("0.00"), (invoiced - po_amt).quantize(CENT, ROUND_HALF_UP))
    if po_amt > Decimal("0.00"):
        util_pct = float((invoiced / po_amt * Decimal("100")).quantize(Decimal("0.1"), ROUND_HALF_UP))
    else:
        util_pct = 0.0
    return {
        "po_amount": po_amt,
        "invoiced_amount": invoiced,
        "remaining_amount": remaining,
        "overage_amount": overage,
        "utilisation_pct": util_pct,
        "has_approved_overage": overage > Decimal("0.00"),
    }


def refresh_po_status(db: Session, po: PurchaseOrder) -> None:
    if po.status == "closed":
        return
    invoiced, _remaining = compute_po_balances(db, po)
    po_amt = Decimal(str(po.amount)).quantize(CENT, ROUND_HALF_UP)
    if invoiced <= Decimal("0.00"):
        po.status = "open"
    elif invoiced >= po_amt:
        po.status = "fully_invoiced"
    else:
        po.status = "partially_invoiced"


def review_invoice(
    db: Session,
    invoice_id: int,
    action: str,
    comment: str,
    reviewer: str,
) -> Invoice:
    with invoice_lock(invoice_id):
        q = db.query(Invoice).filter(Invoice.id == invoice_id, Invoice.is_archived == False)  # noqa: E712
        if _is_postgres_session(db):
            q = q.with_for_update()
        invoice = q.first()
        if not invoice:
            raise HTTPException(status_code=404, detail="Invoice not found")

        action_norm = action.strip().lower()
        allowed = ALLOWED_REVIEW_TRANSITIONS.get(invoice.status, {})
        if action_norm not in allowed:
            raise HTTPException(
                status_code=409,
                detail=(
                    f"Cannot '{action_norm}' invoice in status '{invoice.status}'. "
                    f"Only invoices in 'needs_review' can be manually reviewed."
                ),
            )

        clean_comment = (comment or "").strip()
        if len(clean_comment) < 3:
            raise HTTPException(status_code=422, detail="A review comment (at least 3 characters) is required.")

        with po_lock(invoice.po_id):
            po = lock_po_row(db, invoice.po_id) if invoice.po_id else None

            old_status = invoice.status
            new_status = allowed[action_norm]
            actor = f"reviewer:{(reviewer or 'AP Analyst').strip()}"

            invoice.status = new_status
            invoice.reviewed_by = (reviewer or "AP Analyst").strip()
            invoice.review_comment = clean_comment
            invoice.reviewed_at = utcnow()
            db.flush()

            if po is not None:
                refresh_po_status(db, po)

            db.add(
                AuditEvent(
                    run_id=invoice.run_id,
                    invoice_id=invoice.id,
                    actor=actor,
                    action=f"human_{action_norm}",
                    from_status=old_status,
                    to_status=new_status,
                    details={"comment": clean_comment, "invoice_number": invoice.invoice_number},
                )
            )
            db.commit()
            db.refresh(invoice)
            return invoice


def archive_invoice(db: Session, invoice_id: int, actor: str = "reviewer:AP Analyst") -> Invoice:
    with invoice_lock(invoice_id):
        invoice = db.query(Invoice).filter(Invoice.id == invoice_id).first()
        if not invoice:
            raise HTTPException(status_code=404, detail="Invoice not found")
        if invoice.is_archived:
            return invoice

        with po_lock(invoice.po_id):
            po = lock_po_row(db, invoice.po_id) if invoice.po_id else None

            old_status = invoice.status
            invoice.is_archived = True
            db.flush()

            if po is not None:
                refresh_po_status(db, po)

            db.add(
                AuditEvent(
                    run_id=invoice.run_id,
                    invoice_id=invoice.id,
                    actor=actor,
                    action="invoice_archived",
                    from_status=old_status,
                    to_status="archived",
                    details={"invoice_number": invoice.invoice_number},
                )
            )
            db.commit()
            db.refresh(invoice)
            return invoice
