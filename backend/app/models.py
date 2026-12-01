from datetime import datetime, timezone
import uuid

from sqlalchemy import (
    JSON, Boolean, Column, Date, DateTime, ForeignKey, Integer, Numeric, String, Text,
)
from sqlalchemy.orm import relationship

from app.database import Base


def utcnow():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def new_uuid():
    return uuid.uuid4().hex


Money = lambda: Numeric(14, 2, asdecimal=True)  # noqa: E731


class Vendor(Base):
    __tablename__ = "vendors"
    __table_args__ = {"sqlite_autoincrement": True}

    id = Column(Integer, primary_key=True)
    name = Column(String, nullable=False)
    normalized_name = Column(String, nullable=False, index=True)
    aliases = Column(JSON, default=list)
    gstin = Column(String, unique=True, nullable=True)
    status = Column(String, nullable=False, default="approved")  # approved | blocked | pending
    default_currency = Column(String, default="INR")
    created_at = Column(DateTime, default=utcnow)

    purchase_orders = relationship("PurchaseOrder", back_populates="vendor")


class PurchaseOrder(Base):
    __tablename__ = "purchase_orders"
    __table_args__ = {"sqlite_autoincrement": True}

    id = Column(Integer, primary_key=True)
    po_number = Column(String, unique=True, nullable=False)
    vendor_id = Column(Integer, ForeignKey("vendors.id"), nullable=False)
    description = Column(String, default="")
    currency = Column(String, default="INR")
    amount = Column(Money(), nullable=False)
    tolerance_pct = Column(Numeric(6, 2), nullable=True)   # override of global policy
    tolerance_abs = Column(Money(), nullable=True)
    status = Column(String, default="open")  # open | partially_invoiced | fully_invoiced | closed
    issued_on = Column(Date, nullable=True)
    created_at = Column(DateTime, default=utcnow)

    vendor = relationship("Vendor", back_populates="purchase_orders")


class ProcessingRun(Base):
    __tablename__ = "processing_runs"

    id = Column(String, primary_key=True, default=new_uuid)  # never reused
    filename_original = Column(String, nullable=False)
    source = Column(String, default="upload")  # upload | sample
    sample_id = Column(String, nullable=True)
    file_sha256 = Column(String, index=True, nullable=True)
    file_path = Column(String, nullable=True)
    status = Column(String, default="queued")  # queued | running | completed | failed
    decision = Column(String, nullable=True)  # AUTO_APPROVED | NEEDS_REVIEW | REJECTED
    headline = Column(String, nullable=True)
    explanation = Column(Text, nullable=True)
    reasons = Column(JSON, default=list)
    invoice_id = Column(Integer, nullable=True)  # plain column: avoids a circular FK in SQLite
    created_at = Column(DateTime, default=utcnow)
    started_at = Column(DateTime, nullable=True)
    finished_at = Column(DateTime, nullable=True)
    duration_ms = Column(Integer, nullable=True)

    steps = relationship("RunStep", back_populates="run", order_by="RunStep.seq",
                         cascade="all, delete-orphan")


class RunStep(Base):
    __tablename__ = "run_steps"
    __table_args__ = {"sqlite_autoincrement": True}

    id = Column(Integer, primary_key=True)
    run_id = Column(String, ForeignKey("processing_runs.id"), nullable=False, index=True)
    seq = Column(Integer, nullable=False)
    stage_key = Column(String, nullable=False)
    label = Column(String, nullable=False)
    status = Column(String, default="pending")  # pending | running | passed | warning | failed | skipped
    summary = Column(String, default="")
    details = Column(JSON, default=dict)
    started_at = Column(DateTime, nullable=True)
    duration_ms = Column(Integer, nullable=True)
    updated_at = Column(DateTime, default=utcnow, onupdate=utcnow)

    run = relationship("ProcessingRun", back_populates="steps")


class Invoice(Base):
    __tablename__ = "invoices"
    __table_args__ = {"sqlite_autoincrement": True}  # ids are never reused

    id = Column(Integer, primary_key=True)
    run_id = Column(String, ForeignKey("processing_runs.id"), nullable=False)
    vendor_id = Column(Integer, ForeignKey("vendors.id"), nullable=True)
    vendor_name_raw = Column(String, nullable=True)
    vendor_gstin = Column(String, nullable=True)
    invoice_number = Column(String, nullable=True)
    invoice_number_norm = Column(String, nullable=True, index=True)
    invoice_date = Column(Date, nullable=True)
    due_date = Column(Date, nullable=True)
    currency = Column(String, default="INR")
    subtotal = Column(Money(), nullable=True)
    discount = Column(Money(), nullable=True)
    tax_total = Column(Money(), nullable=True)
    cgst = Column(Money(), nullable=True)
    sgst = Column(Money(), nullable=True)
    igst = Column(Money(), nullable=True)
    round_off = Column(Money(), nullable=True)
    total = Column(Money(), nullable=True)
    tax_inclusive = Column(Boolean, default=False)
    po_number_raw = Column(String, nullable=True)
    po_id = Column(Integer, ForeignKey("purchase_orders.id"), nullable=True)
    po_match_type = Column(String, nullable=True)  # explicit | inferred | none
    file_sha256 = Column(String, index=True)
    source_type = Column(String)        # text | ocr | vision
    extraction_method = Column(String)  # llm | rules
    decision = Column(String)           # system decision
    status = Column(String, index=True)  # auto_approved | needs_review | approved | rejected
    is_duplicate = Column(Boolean, default=False)
    duplicate_of_id = Column(Integer, ForeignKey("invoices.id"), nullable=True)
    reviewed_by = Column(String, nullable=True)
    review_comment = Column(Text, nullable=True)
    reviewed_at = Column(DateTime, nullable=True)
    is_archived = Column(Boolean, default=False)
    created_at = Column(DateTime, default=utcnow)

    vendor = relationship("Vendor")
    purchase_order = relationship("PurchaseOrder")
    lines = relationship("InvoiceLine", back_populates="invoice", order_by="InvoiceLine.line_no",
                         cascade="all, delete-orphan")


class InvoiceLine(Base):
    __tablename__ = "invoice_lines"
    __table_args__ = {"sqlite_autoincrement": True}

    id = Column(Integer, primary_key=True)
    invoice_id = Column(Integer, ForeignKey("invoices.id"), nullable=False)
    line_no = Column(Integer)
    description = Column(String)
    quantity = Column(Numeric(14, 3), nullable=True)
    unit_price = Column(Money(), nullable=True)
    amount = Column(Money(), nullable=True)

    invoice = relationship("Invoice", back_populates="lines")


class AuditEvent(Base):
    """Append-only. Rows are never updated or deleted by the application."""
    __tablename__ = "audit_events"
    __table_args__ = {"sqlite_autoincrement": True}

    id = Column(Integer, primary_key=True)
    run_id = Column(String, ForeignKey("processing_runs.id"), nullable=True, index=True)
    invoice_id = Column(Integer, ForeignKey("invoices.id"), nullable=True, index=True)
    actor = Column(String, nullable=False, default="system")
    action = Column(String, nullable=False)
    from_status = Column(String, nullable=True)
    to_status = Column(String, nullable=True)
    details = Column(JSON, default=dict)
    created_at = Column(DateTime, default=utcnow)


class ExtractionCache(Base):
    """Caches LLM extraction per file hash: re-running a file is free and deterministic."""
    __tablename__ = "extraction_cache"

    file_sha256 = Column(String, primary_key=True)
    method = Column(String, primary_key=True)
    payload = Column(JSON)
    created_at = Column(DateTime, default=utcnow)
