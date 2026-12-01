"""Analytics aggregations for the Dashboard and Analytics views.

Maintains strict consistency between Dashboard KPIs, Charts, and the Review Queue:
- `open_exceptions` ALWAYS equals the active (non-archived) invoices in `needs_review`.
- `by_status` reflects current active (non-archived) invoice statuses so approving,
  rejecting, or archiving an invoice updates the chart and KPIs together.
- `by_decision` reflects completed run system decisions (excluding failed runs).
"""
from __future__ import annotations

from collections import Counter
from decimal import Decimal
from typing import Any, Dict, List

from sqlalchemy.orm import Session

from app.models import Invoice, ProcessingRun, PurchaseOrder
from app.services.invoice_state import compute_po_metrics


def get_analytics_summary(db: Session) -> Dict[str, Any]:
    completed_runs = (
        db.query(ProcessingRun)
        .filter(ProcessingRun.status == "completed")
        .order_by(ProcessingRun.created_at.desc())
        .all()
    )
    active_invoices = (
        db.query(Invoice)
        .filter(Invoice.is_archived == False)  # noqa: E712
        .all()
    )

    # Current active invoice status breakdown (1:1 consistent with Review Queue & Invoices list)
    status_counts = Counter(i.status for i in active_invoices)
    active_auto_approved = status_counts.get("auto_approved", 0)
    active_human_approved = status_counts.get("approved", 0)
    open_exceptions = status_counts.get("needs_review", 0)
    active_rejected = status_counts.get("rejected", 0)

    # Completed run initial system decisions (strictly excludes failed/incomplete runs)
    by_decision_counts = Counter(r.decision for r in completed_runs if r.decision)
    total_runs = len(completed_runs)
    auto_approved_runs = by_decision_counts.get("AUTO_APPROVED", 0)
    needs_review_runs = by_decision_counts.get("NEEDS_REVIEW", 0)
    rejected_runs = by_decision_counts.get("REJECTED", 0)

    approved_invoices = [i for i in active_invoices if i.status in ("auto_approved", "approved")]
    total_spend_approved = sum((Decimal(str(i.total or 0)) for i in approved_invoices), Decimal("0.00"))
    total_tax_approved = sum((Decimal(str(i.tax_total or 0)) for i in approved_invoices), Decimal("0.00"))
    total_value_processed = sum(
        (Decimal(str(i.total or 0)) for i in active_invoices if not i.is_duplicate),
        Decimal("0.00"),
    )

    # Top exception / rejection codes across completed runs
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

    # PO utilisation (Decimal-accurate)
    pos = db.query(PurchaseOrder).order_by(PurchaseOrder.po_number.asc()).all()
    po_utilisation: List[Dict[str, Any]] = []
    for po in pos:
        metrics = compute_po_metrics(db, po)
        po_utilisation.append({
            "po_number": po.po_number,
            "vendor": po.vendor.name if po.vendor else "—",
            "amount": float(metrics["po_amount"]),
            "invoiced": float(metrics["invoiced_amount"]),
            "remaining": float(metrics["remaining_amount"]),
            "overage_amount": float(metrics["overage_amount"]),
            "utilisation_pct": metrics["utilisation_pct"],
            "has_approved_overage": metrics["has_approved_overage"],
            "status": po.status,
        })

    # Vendor spend (approved active invoices)
    vendor_totals: Dict[str, Decimal] = {}
    for inv in approved_invoices:
        name = inv.vendor.name if inv.vendor else (inv.vendor_name_raw or "Unknown")
        vendor_totals[name] = vendor_totals.get(name, Decimal("0.00")) + Decimal(str(inv.total or 0))
    vendor_spend = [
        {"vendor": k, "amount": float(v)}
        for k, v in sorted(vendor_totals.items(), key=lambda kv: kv[1], reverse=True)
    ]

    durations = [r.duration_ms for r in completed_runs if r.duration_ms is not None]
    avg_duration = round(sum(durations) / len(durations)) if durations else 0

    return {
        "total_runs": total_runs,
        "total_invoices": len(active_invoices),
        "auto_approved": auto_approved_runs,
        "human_approved": active_human_approved,
        "needs_review": open_exceptions,  # consistent with Review Queue & open_exceptions
        "needs_review_historical_runs": needs_review_runs,
        "rejected": active_rejected,
        "rejected_runs": rejected_runs,
        "open_exceptions": open_exceptions,
        "auto_approval_rate": round(auto_approved_runs / total_runs * 100, 1) if total_runs else 0.0,
        "total_spend_approved": float(total_spend_approved),
        "total_tax_approved": float(total_tax_approved),
        "total_value_processed": float(total_value_processed),
        "avg_duration_ms": avg_duration,
        # Current active invoice status distribution (consistent with Open Exceptions & Review Queue)
        "by_status": [
            {"name": "Auto-Approved", "key": "AUTO_APPROVED", "value": active_auto_approved},
            {"name": "Human Approved", "key": "APPROVED", "value": active_human_approved},
            {"name": "Open Review", "key": "NEEDS_REVIEW", "value": open_exceptions},
            {"name": "Rejected", "key": "REJECTED", "value": active_rejected},
        ],
        # Historical completed run decisions
        "by_decision": [
            {"name": "Auto-Approved", "key": "AUTO_APPROVED", "value": auto_approved_runs},
            {"name": "Needs Review", "key": "NEEDS_REVIEW", "value": needs_review_runs},
            {"name": "Rejected", "key": "REJECTED", "value": rejected_runs},
        ],
        "top_exception_reasons": top_reasons,
        "po_utilisation": po_utilisation,
        "vendor_spend": vendor_spend,
    }
