"""Pydantic schema shared by both the LLM extractor and the rule-based fallback."""
from __future__ import annotations

from typing import Dict, List, Optional
from pydantic import BaseModel, Field


class ExtractedLine(BaseModel):
    line_no: int = 1
    description: str
    quantity: Optional[float] = None
    unit_price: Optional[float] = None
    amount: Optional[float] = None


class ExtractedInvoice(BaseModel):
    vendor_name: Optional[str] = None
    vendor_gstin: Optional[str] = None
    invoice_number: Optional[str] = None
    invoice_date: Optional[str] = None
    due_date: Optional[str] = None
    po_number: Optional[str] = None
    currency: str = "INR"
    subtotal: Optional[float] = None
    discount: Optional[float] = None
    taxable_amount: Optional[float] = None
    cgst: Optional[float] = None
    sgst: Optional[float] = None
    igst: Optional[float] = None
    tax_total: Optional[float] = None
    round_off: Optional[float] = None
    total: Optional[float] = None
    tax_inclusive: bool = False
    line_items: List[ExtractedLine] = Field(default_factory=list)
    evidence: Dict[str, str] = Field(default_factory=dict)
    confidence: Dict[str, float] = Field(default_factory=dict)
