"""Analytics aggregations for the Dashboard and Analytics views."""
from __future__ import annotations

from collections import Counter
from decimal import Decimal
from typing import Any, Dict, List

from sqlalchemy.orm import Session

from app.models import Invoice, ProcessingRun, PurchaseOrder
from app.services.invoice_state import compute_po_balances


def get_analytics_summary(db: Session) -> Dict[str, Any]:
    runs = db.query(ProcessingRun).order_by(ProcessingRun.created_at.desc()).all()
    invoices = db.query(Invoice).filter(Invoice.is_archived == False).all()  # noqa: E712

    by_decision = Counter(r.decision for r in runs if r.decision)
    completed_runs = [r for r in runs if r.status == "completed"]
    total_runs = len(completed_runs)
    auto_approved = by_decision.get("AUTO_APPROVED", 0)
    needs_review_decisions = by_decision.get("NEEDS_REVIEW", 0)
    rejected_decisions = by_decision.get("REJECTED", 0)

    open_exceptions = sum(1 for i in invoices if i.status == "needs_review")
    approved_invoices = [i for i in invoices if i.status in ("auto_approved", "approved")]
    total_spend_approved = sum((Decimal(str(i.total or 0)) for i in approved_invoices), Decimal("0.00"))
    total_tax_approved = sum((Decimal(str(i.tax_total or 0)) for i in approved_invoices), Decimal("0.00"))
    total_value_processed = sum((Decimal(str(i.total or 0)) for i in invoices if not i.is_duplicate), Decimal("0.00"))

    # Top exception / rejection codes across runs
    reason_counts: Counter = Counter()
    for r in completed_runs:
        for reason in (r.reasons or []):
            code = reason.get("code")
            if code and code != "ALL_CHECKS_PASSED":
                reason_counts[code] += 1

    top_reasons = [
        {"code": code, "label": code.replace("_", " ").title(), "count": count}
        for code, count in reason_counts.most_common(6)
    ]

    # PO utilisation
    pos = db.query(PurchaseOrder).order_by(PurchaseOrder.po_number.asc()).all()
    po_utilisation: List[Dict[str, Any]] = []
    for po in pos:
        invoiced, remaining = compute_po_balances(db, po)
        po_amt = Decimal(str(po.amount))
        pct = round(float(invoiced / po_amt * 100), 1) if po_amt > 0 else 0.0
        po_utilisation.append({
            "po_number": po.po_number,
            "vendor": po.vendor.name if po.vendor else "—",
            "amount": float(po_amt),
            "invoiced": float(invoiced),
            "remaining": float(remaining),
            "utilisation_pct": pct,
            "status": po.status,
        })

    # Vendor spend (approved)
    vendor_totals: Dict[str, Decimal] = {}
    for inv in approved_invoices:
        name = inv.vendor.name if inv.vendor else (inv.vendor_name_raw or "Unknown")
        vendor_totals[name] = vendor_totals.get(name, Decimal("0.00")) + Decimal(str(inv.total or 0))
    vendor_spend = [
        {"vendor": k, "amount": float(v)}
        for k, v in sorted(vendor_totals.items(), key=lambda kv: kv[1], reverse=True)
    ]

    avg_duration = (
        round(sum(r.duration_ms for r in completed_runs if r.duration_ms is not None) / max(len(completed_runs), 1))
        if completed_runs
        else 0
    )

    return {
        "total_runs": total_runs,
        "total_invoices": len(invoices),
        "auto_approved": auto_approved,
        "needs_review": needs_review_decisions,
        "rejected": rejected_decisions,
        "open_exceptions": open_exceptions,
        "auto_approval_rate": round(auto_approved / total_runs * 100, 1) if total_runs else 0.0,
        "total_spend_approved": float(total_spend_approved),
        "total_tax_approved": float(total_tax_approved),
        "total_value_processed": float(total_value_processed),
        "avg_duration_ms": avg_duration,
        "by_decision": [
            {"name": "Auto-Approved", "key": "AUTO_APPROVED", "value": auto_approved},
            {"name": "Needs Review", "key": "NEEDS_REVIEW", "value": needs_review_decisions},
            {"name": "Rejected", "key": "REJECTED", "value": rejected_decisions},
        ],
        "top_exception_reasons": top_reasons,
        "po_utilisation": po_utilisation,
        "vendor_spend": vendor_spend,
    }
