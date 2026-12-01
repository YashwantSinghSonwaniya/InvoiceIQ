"""API request/response Pydantic schemas."""
from __future__ import annotations

from datetime import date, datetime
from typing import Any, Dict, List, Optional
from pydantic import BaseModel, ConfigDict, Field


class ReviewRequest(BaseModel):
    action: str = Field(..., pattern="^(approve|reject)$")
    comment: str = Field(..., min_length=3, max_length=1000)
    reviewer: str = Field(default="AP Analyst", max_length=120)


class RunStepOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    seq: int
    stage_key: str
    label: str
    status: str
    summary: str
    details: Dict[str, Any] = Field(default_factory=dict)
    started_at: Optional[datetime] = None
    duration_ms: Optional[int] = None


class RunSummaryOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    filename_original: str
    source: str
    sample_id: Optional[str] = None
    status: str
    decision: Optional[str] = None
    headline: Optional[str] = None
    explanation: Optional[str] = None
    reasons: List[Dict[str, Any]] = Field(default_factory=list)
    invoice_id: Optional[int] = None
    created_at: datetime
    started_at: Optional[datetime] = None
    finished_at: Optional[datetime] = None
    duration_ms: Optional[int] = None


class InvoiceLineOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    line_no: int
    description: str
    quantity: Optional[float] = None
    unit_price: Optional[float] = None
    amount: Optional[float] = None


class InvoiceOut(BaseModel):
    id: int
    run_id: str
    vendor_id: Optional[int] = None
    vendor_name: Optional[str] = None
    vendor_name_raw: Optional[str] = None
    vendor_gstin: Optional[str] = None
    invoice_number: Optional[str] = None
    invoice_date: Optional[date] = None
    due_date: Optional[date] = None
    currency: str = "INR"
    subtotal: Optional[float] = None
    discount: Optional[float] = None
    tax_total: Optional[float] = None
    cgst: Optional[float] = None
    sgst: Optional[float] = None
    igst: Optional[float] = None
    round_off: Optional[float] = None
    total: Optional[float] = None
    tax_inclusive: bool = False
    po_number_raw: Optional[str] = None
    po_id: Optional[int] = None
    po_number: Optional[str] = None
    po_match_type: Optional[str] = None
    source_type: Optional[str] = None
    extraction_method: Optional[str] = None
    decision: Optional[str] = None
    status: str
    is_duplicate: bool = False
    duplicate_of_id: Optional[int] = None
    reviewed_by: Optional[str] = None
    review_comment: Optional[str] = None
    reviewed_at: Optional[datetime] = None
    created_at: datetime
    lines: List[InvoiceLineOut] = Field(default_factory=list)
