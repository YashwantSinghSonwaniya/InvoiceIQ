"""Invoice listing, detail, human review workflow, and soft archive."""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import AuditEvent, Invoice
from app.routers.runs import _serialize_invoice_brief
from app.schemas import ReviewRequest
from app.services.invoice_state import archive_invoice, review_invoice

router = APIRouter(prefix="/api/invoices", tags=["invoices"])


@router.get("")
def list_invoices(
    status: Optional[str] = Query(default=None),
    include_archived: bool = Query(default=False),
    db: Session = Depends(get_db),
):
    q = db.query(Invoice)
    if not include_archived:
        q = q.filter(Invoice.is_archived == False)  # noqa: E712
    if status:
        q = q.filter(Invoice.status == status)
    rows = q.order_by(Invoice.id.desc()).all()
    return [_serialize_invoice_brief(inv) for inv in rows]


@router.get("/{invoice_id}")
def get_invoice(invoice_id: int, db: Session = Depends(get_db)):
    inv = db.query(Invoice).filter(Invoice.id == invoice_id).first()
    if not inv:
        raise HTTPException(status_code=404, detail="Invoice not found")
    data = _serialize_invoice_brief(inv)
    events = (
        db.query(AuditEvent)
        .filter(AuditEvent.invoice_id == inv.id)
        .order_by(AuditEvent.id.asc())
        .all()
    )
    data["audit_events"] = [
        {
            "id": e.id,
            "actor": e.actor,
            "action": e.action,
            "from_status": e.from_status,
            "to_status": e.to_status,
            "details": e.details or {},
            "created_at": e.created_at.isoformat() if e.created_at else None,
        }
        for e in events
    ]
    return data


@router.post("/{invoice_id}/review")
def submit_review(invoice_id: int, body: ReviewRequest, db: Session = Depends(get_db)):
    inv = review_invoice(
        db=db,
        invoice_id=invoice_id,
        action=body.action,
        comment=body.comment,
        reviewer=body.reviewer,
    )
    return _serialize_invoice_brief(inv)


@router.post("/{invoice_id}/archive")
def archive(invoice_id: int, db: Session = Depends(get_db)):
    inv = archive_invoice(db=db, invoice_id=invoice_id)
    return {"id": inv.id, "archived": True}
