from sqlalchemy.orm import Session
from sqlalchemy import func
from app.models import Invoice

def get_analytics(db: Session):
    total_invoices = db.query(Invoice).count()
    total_amount = db.query(func.sum(Invoice.total)).scalar() or 0
    total_tax = db.query(func.sum(Invoice.tax)).scalar() or 0

    return {
        "total_invoices": total_invoices,
        "total_amount": round(total_amount, 2),
        "total_tax": round(total_tax, 2),
    }
