"""Reference data (vendors, purchase orders), audit trail, analytics, health, and demo reset."""
from __future__ import annotations

import hmac
from typing import Optional

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.analytics import get_analytics_summary
from app.config import DEMO_KEY, DEMO_MODE, LLM_MODEL, TOLERANCE_ABS, TOLERANCE_PCT
from app.database import engine, get_db
from app.extractors.llm import is_llm_configured
from app.models import AuditEvent, Invoice, ProcessingRun, PurchaseOrder, Vendor
from app.pipeline.stages import is_tesseract_available
from app.seed import reset_demo_data
from app.services.invoice_state import compute_po_metrics
from app.storage import is_tigris_configured

router = APIRouter(prefix="/api", tags=["reference"])


@router.get("/vendors")
def list_vendors(db: Session = Depends(get_db)):
    vendors = db.query(Vendor).order_by(Vendor.name.asc()).all()
    return [
        {
            "id": v.id,
            "name": v.name,
            "aliases": v.aliases or [],
            "gstin": v.gstin,
            "status": v.status,
            "default_currency": v.default_currency,
            "po_count": len(v.purchase_orders),
        }
        for v in vendors
    ]


@router.get("/purchase-orders")
def list_purchase_orders(db: Session = Depends(get_db)):
    pos = db.query(PurchaseOrder).order_by(PurchaseOrder.po_number.asc()).all()
    out = []
    for po in pos:
        metrics = compute_po_metrics(db, po)
        out.append({
            "id": po.id,
            "po_number": po.po_number,
            "vendor_id": po.vendor_id,
            "vendor_name": po.vendor.name if po.vendor else "—",
            "description": po.description,
            "currency": po.currency,
            "amount": float(metrics["po_amount"]),
            "invoiced_amount": float(metrics["invoiced_amount"]),
            "remaining_amount": float(metrics["remaining_amount"]),
            "overage_amount": float(metrics["overage_amount"]),
            "utilisation_pct": metrics["utilisation_pct"],
            "has_approved_overage": metrics["has_approved_overage"],
            "tolerance_pct": float(po.tolerance_pct) if po.tolerance_pct is not None else float(TOLERANCE_PCT),
            "tolerance_abs": float(po.tolerance_abs) if po.tolerance_abs is not None else float(TOLERANCE_ABS),
            "status": po.status,
            "issued_on": po.issued_on.isoformat() if po.issued_on else None,
        })
    return out


@router.get("/audit-events")
def list_audit_events(
    invoice_id: Optional[int] = Query(default=None),
    run_id: Optional[str] = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
    db: Session = Depends(get_db),
):
    q = db.query(AuditEvent)
    if invoice_id is not None:
        q = q.filter(AuditEvent.invoice_id == invoice_id)
    if run_id:
        q = q.filter(AuditEvent.run_id == run_id)
    events = q.order_by(AuditEvent.id.desc()).limit(limit).all()

    inv_ids = {e.invoice_id for e in events if e.invoice_id is not None}
    inv_map = {}
    if inv_ids:
        for inv in db.query(Invoice).filter(Invoice.id.in_(inv_ids)).all():
            inv_map[inv.id] = {
                "invoice_number": inv.invoice_number,
                "vendor_name": inv.vendor.name if inv.vendor else inv.vendor_name_raw,
            }

    run_ids = {e.run_id for e in events if e.run_id}
    run_fname_map = {}
    if run_ids:
        for rid, fname in (
            db.query(ProcessingRun.id, ProcessingRun.filename_original)
            .filter(ProcessingRun.id.in_(run_ids))
            .all()
        ):
            run_fname_map[rid] = fname

    return [
        {
            "id": e.id,
            "run_id": e.run_id,
            "filename_original": run_fname_map.get(e.run_id) if e.run_id else None,
            "invoice_id": e.invoice_id,
            "invoice_number": inv_map.get(e.invoice_id, {}).get("invoice_number") if e.invoice_id else None,
            "vendor_name": inv_map.get(e.invoice_id, {}).get("vendor_name") if e.invoice_id else None,
            "actor": e.actor,
            "action": e.action,
            "from_status": e.from_status,
            "to_status": e.to_status,
            "details": e.details or {},
            "created_at": e.created_at.isoformat() if e.created_at else None,
        }
        for e in events
    ]


@router.get("/analytics/summary")
def analytics_summary(db: Session = Depends(get_db)):
    return get_analytics_summary(db)


@router.get("/health")
def health(db: Session = Depends(get_db)):
    db.execute(text("SELECT 1"))
    vendor_count = db.query(Vendor).count()
    po_count = db.query(PurchaseOrder).count()
    return {
        "status": "ok",
        "db": "connected",
        "db_dialect": engine.dialect.name,
        "vendors": vendor_count,
        "purchase_orders": po_count,
        "llm_configured": is_llm_configured(),
        "llm_model": LLM_MODEL if is_llm_configured() else None,
        "ocr_available": is_tesseract_available(),
        "storage_backend": "tigris" if is_tigris_configured() else "local",
        "demo_mode": DEMO_MODE,
        "reset_enabled": bool(DEMO_MODE and DEMO_KEY),
        "policy": {
            "tolerance_pct": float(TOLERANCE_PCT),
            "tolerance_abs": float(TOLERANCE_ABS),
        },
    }


@router.post("/admin/reset-demo")
def reset_demo(x_demo_key: Optional[str] = Header(default=None)):
    """Fail-closed demo reset: requires DEMO_MODE=true AND a non-empty server DEMO_KEY."""
    if not DEMO_MODE or not DEMO_KEY:
        raise HTTPException(
            status_code=403,
            detail="Demo reset is disabled (requires DEMO_MODE=true and server DEMO_KEY configured).",
        )
    if not x_demo_key or not hmac.compare_digest(x_demo_key, DEMO_KEY):
        raise HTTPException(status_code=403, detail="Invalid or missing X-Demo-Key header.")
    reset_demo_data()
    return {"status": "reset", "message": "Demo database reseeded cleanly"}
