from fastapi import FastAPI, Depends, UploadFile, File, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy.orm import Session
import shutil
import os
from sqlalchemy import inspect, text

from app.database import Base, engine, get_db
from app.models import Invoice, PurchaseOrder, AuditLog
from app.schemas import InvoiceResponse
from app.processor import extract_invoice_data, validate_invoice_data
from app.analytics import get_analytics

Base.metadata.create_all(bind=engine)

with engine.begin() as connection:
    columns = [
        column["name"]
        for column in inspect(engine).get_columns("invoices")
    ]

    if "discount" not in columns:
        connection.execute(
            text("ALTER TABLE invoices ADD COLUMN discount FLOAT DEFAULT 0")
        )

db = next(get_db())
try:
    if db.query(PurchaseOrder).count() == 0:
        db.add_all([
            PurchaseOrder(
                po_number="PO-2026-001",
                vendor="HCL",
                amount=55370
            ),
            PurchaseOrder(
                po_number="PO-2026-002",
                vendor="Zamp",
                amount=101800
            ),
            PurchaseOrder(
                po_number="PO-2026-003",
                vendor="Microsoft",
                amount=75000
            ),
        ])
        db.commit()
finally:
    db.close()

app = FastAPI(title="InvoiceIQ API")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

os.makedirs("uploads", exist_ok=True)

@app.get("/")
def home():
    return {"message": "InvoiceIQ API is running"}

@app.post("/api/invoices", response_model=InvoiceResponse)
async def upload_invoice(file: UploadFile = File(...), db: Session = Depends(get_db)):
    if not file.filename.lower().endswith(".pdf"):
        raise HTTPException(status_code=400, detail="Only PDF files are supported")

    path = os.path.join("uploads", file.filename)

    with open(path, "wb") as buffer:
        shutil.copyfileobj(file.file, buffer)

    
    try:
        data = extract_invoice_data(path)

        errors = validate_invoice_data(data)

        if errors:
            raise HTTPException(
                status_code=422,
                detail={"message": "Invoice validation failed", "errors": errors}
            )

        # Check for duplicate invoice
        if data["invoice_number"] != "Unknown":
            existing = db.query(Invoice).filter(
                Invoice.vendor == data["vendor"],
                Invoice.invoice_number == data["invoice_number"]
            ).first()

            if existing:
                raise HTTPException(
                    status_code=409,
                    detail="Duplicate invoice detected! This invoice already exists."
                )

        invoice = Invoice(filename=file.filename, **data)
        db.add(invoice)
        db.commit()
        db.refresh(invoice)
        return invoice

    except HTTPException:
        raise
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=500, detail=str(e))

@app.get("/api/invoices", response_model=list[InvoiceResponse])
def list_invoices(db: Session = Depends(get_db)):
    return db.query(Invoice).order_by(Invoice.id.desc()).all()

@app.get("/api/purchase-orders")
def list_purchase_orders(db: Session = Depends(get_db)):
    return db.query(PurchaseOrder).all()

@app.get("/api/invoices/{invoice_id}/match-po")
def match_purchase_order(
    invoice_id: int,
    db: Session = Depends(get_db)
):
    invoice = db.query(Invoice).filter(
        Invoice.id == invoice_id
    ).first()

    if not invoice:
        raise HTTPException(status_code=404, detail="Invoice not found")

    po = db.query(PurchaseOrder).filter(
        PurchaseOrder.vendor.ilike(invoice.vendor),
        PurchaseOrder.status == "Open"
    ).first()

    if not po:
        return {"match": False, "message": "No matching PO found"}

    amount_match = abs(invoice.total - po.amount) <= 1

    return {
        "match": amount_match,
        "invoice_number": invoice.invoice_number,
        "po_number": po.po_number,
        "vendor": po.vendor,
        "invoice_amount": invoice.total,
        "po_amount": po.amount,
        "message": "PO matched successfully" if amount_match else "Amount mismatch - manual review required"
    }

@app.get("/api/analytics")
def analytics(db: Session = Depends(get_db)):
    return get_analytics(db)


@app.put("/api/invoices/{invoice_id}/approve")
def approve_invoice(invoice_id: int, db: Session = Depends(get_db)):
    invoice = db.query(Invoice).filter(Invoice.id == invoice_id).first()

    if not invoice:
        raise HTTPException(status_code=404, detail="Invoice not found")

    invoice.status = "Approved"

    db.add(AuditLog(
        invoice_id=invoice.id,
        action="Approved",
        details="Invoice approved successfully"
    ))

    db.commit()
    return {"message": "Invoice approved", "status": invoice.status}


@app.put("/api/invoices/{invoice_id}/reject")
def reject_invoice(invoice_id: int, db: Session = Depends(get_db)):
    invoice = db.query(Invoice).filter(Invoice.id == invoice_id).first()

    if not invoice:
        raise HTTPException(status_code=404, detail="Invoice not found")

    invoice.status = "Rejected"

    db.add(AuditLog(
        invoice_id=invoice.id,
        action="Rejected",
        details="Invoice rejected"
    ))

    db.commit()
    return {"message": "Invoice rejected", "status": invoice.status}


@app.get("/api/audit-logs")
def get_audit_logs(db: Session = Depends(get_db)):
    return db.query(AuditLog).order_by(AuditLog.timestamp.desc()).all()

@app.delete("/api/invoices/{invoice_id}")
def delete_invoice(invoice_id: int, db: Session = Depends(get_db)):
    invoice = db.query(Invoice).filter(Invoice.id == invoice_id).first()
    if not invoice:
        raise HTTPException(status_code=404, detail="Invoice not found")
    db.delete(invoice)
    db.commit()
    return {"message": "Invoice deleted"}
