"""Deterministic state transitions for Invoices and Purchase Orders."""
from __future__ import annotations

from decimal import Decimal
from typing import Tuple

from fastapi import HTTPException
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.models import AuditEvent, Invoice, PurchaseOrder, utcnow
from app.normalize import CENT

ALLOWED_REVIEW_TRANSITIONS = {
    "needs_review": {"approve": "approved", "reject": "rejected"},
}


def compute_po_balances(db: Session, po: PurchaseOrder) -> Tuple[Decimal, Decimal]:
    """Return (invoiced_to_date, remaining_balance) for a PO.
    Only non-archived, non-duplicate approved / auto-approved invoices consume PO balance.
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
    invoiced = Decimal(str(total or 0)).quantize(CENT)
    po_amt = Decimal(str(po.amount)).quantize(CENT)
    remaining = max(Decimal("0.00"), (po_amt - invoiced).quantize(CENT))
    return invoiced, remaining


def refresh_po_status(db: Session, po: PurchaseOrder) -> None:
    if po.status == "closed":
        return
    invoiced, _remaining = compute_po_balances(db, po)
    po_amt = Decimal(str(po.amount)).quantize(CENT)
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
    invoice = db.query(Invoice).filter(Invoice.id == invoice_id, Invoice.is_archived == False).first()  # noqa: E712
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

    old_status = invoice.status
    new_status = allowed[action_norm]
    actor = f"reviewer:{(reviewer or 'AP Analyst').strip()}"

    invoice.status = new_status
    invoice.reviewed_by = (reviewer or "AP Analyst").strip()
    invoice.review_comment = clean_comment
    invoice.reviewed_at = utcnow()

    if invoice.po_id:
        po = db.query(PurchaseOrder).filter(PurchaseOrder.id == invoice.po_id).first()
        if po:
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
    invoice = db.query(Invoice).filter(Invoice.id == invoice_id).first()
    if not invoice:
        raise HTTPException(status_code=404, detail="Invoice not found")
    if invoice.is_archived:
        return invoice

    old_status = invoice.status
    invoice.is_archived = True
    if invoice.po_id:
        po = db.query(PurchaseOrder).filter(PurchaseOrder.id == invoice.po_id).first()
        if po:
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
