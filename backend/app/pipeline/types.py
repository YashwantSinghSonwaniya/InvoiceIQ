"""Core data types shared across pipeline stages."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any, Dict, List, Optional

from app.extractors.schema import ExtractedInvoice

# Ordered list of stages shown in the live processing timeline.
STAGE_CATALOG = [
    ("intake", "File Validation & Fingerprint"),
    ("text_layer", "Text Extraction / OCR"),
    ("extract", "Structured Data Extraction"),
    ("normalize", "Data Normalization"),
    ("validate", "Field & Arithmetic Validation"),
    ("duplicate", "Duplicate Detection"),
    ("vendor", "Approved Vendor Verification"),
    ("po_identify", "Purchase Order Identification"),
    ("po_match", "PO Matching & Tolerance Check"),
    ("risk", "Risk & Exception Analysis"),
    ("decision", "Deterministic Decision Engine"),
    ("persist", "Record Persistence & Audit"),
]


@dataclass
class StageResult:
    status: str  # passed | warning | failed | skipped
    summary: str
    details: Dict[str, Any] = field(default_factory=dict)
    terminal: bool = False  # If True, skip remaining business stages and go to decision


@dataclass
class RuleFinding:
    rule_id: str
    severity: str  # pass | warning | fail
    code: str
    message: str
    details: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "rule_id": self.rule_id,
            "severity": self.severity,
            "code": self.code,
            "message": self.message,
            "details": self.details,
        }


@dataclass
class NormalizedInvoice:
    vendor_name: Optional[str] = None
    vendor_gstin: Optional[str] = None
    invoice_number: Optional[str] = None
    invoice_number_norm: Optional[str] = None
    invoice_date: Optional[date] = None
    due_date: Optional[date] = None
    po_number: Optional[str] = None
    po_number_norm: Optional[str] = None
    currency: str = "INR"
    subtotal: Optional[Decimal] = None
    discount: Decimal = Decimal("0.00")
    taxable_amount: Optional[Decimal] = None
    cgst: Optional[Decimal] = None
    sgst: Optional[Decimal] = None
    igst: Optional[Decimal] = None
    tax_total: Decimal = Decimal("0.00")
    round_off: Decimal = Decimal("0.00")
    total: Optional[Decimal] = None
    tax_inclusive: bool = False
    line_items: List[Dict[str, Any]] = field(default_factory=list)


@dataclass
class PipelineContext:
    run_id: str
    filename_original: str
    incoming_path: Path
    stored_path: Optional[Path] = None
    stored_ref: Optional[str] = None
    file_sha256: Optional[str] = None
    file_size: int = 0
    page_count: int = 0

    raw_text: str = ""
    page_images_png: List[bytes] = field(default_factory=list)
    source_type: str = "text"  # text | ocr | vision
    ocr_confidence: Optional[float] = None
    ocr_available: bool = False

    extraction_method: str = "rules"  # llm | rules
    extracted: Optional[ExtractedInvoice] = None
    rules_extracted: Optional[ExtractedInvoice] = None
    normalized: NormalizedInvoice = field(default_factory=NormalizedInvoice)

    # Matching & verification state
    duplicate_exact: Optional[Dict[str, Any]] = None
    duplicate_near: Optional[Dict[str, Any]] = None
    vendor_match: Optional[Dict[str, Any]] = None
    po_match: Optional[Dict[str, Any]] = None

    findings: List[RuleFinding] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    risk_flags: List[str] = field(default_factory=list)
    risk_score: int = 0

    # Final decision
    decision: str = "NEEDS_REVIEW"  # AUTO_APPROVED | NEEDS_REVIEW | REJECTED
    headline: str = ""
    explanation: str = ""
    fired_rules: List[Dict[str, Any]] = field(default_factory=list)
    invoice_id: Optional[int] = None

    def add_finding(
        self,
        rule_id: str,
        severity: str,
        code: str,
        message: str,
        details: Optional[Dict[str, Any]] = None,
    ) -> None:
        self.findings.append(
            RuleFinding(
                rule_id=rule_id,
                severity=severity,
                code=code,
                message=message,
                details=details or {},
            )
        )
        if severity == "warning":
            self.warnings.append(message)
