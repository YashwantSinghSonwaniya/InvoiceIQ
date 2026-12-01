from pydantic import BaseModel
from datetime import datetime
from typing import Optional

class InvoiceResponse(BaseModel):
    id: int
    filename: str
    vendor: str
    invoice_number: str
    invoice_date: str
    due_date: str
    subtotal: float
    discount: float
    tax: float
    total: float
    status: str
    created_at: datetime

    class Config:
        from_attributes = True
