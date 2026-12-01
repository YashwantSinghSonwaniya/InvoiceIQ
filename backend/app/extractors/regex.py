"""Hardened deterministic rule-based invoice extractor.

Serves as both the offline/no-API-key primary parser and the independent cross-check
for the LLM extractor. Extracts structured fields, line items, and per-field evidence
snippets from normalized invoice text.
"""
from __future__ import annotations

import re
from typing import Dict, List, Optional, Tuple

from app.extractors.schema import ExtractedInvoice, ExtractedLine
from app.normalize import normalize_text, to_money

_HEADER_SKIP = {
    "invoice", "tax invoice", "bill", "gst invoice", "proforma invoice",
    "original for recipient", "duplicate for transporter", "cash memo",
}

_DATE_PAT = (
    r"(\d{1,2}\s+[A-Za-z]{3,9},?\s+\d{4}"
    r"|\d{1,2}[/-]\d{1,2}[/-]\d{2,4}"
    r"|\d{4}-\d{2}-\d{2}"
    r"|[A-Za-z]{3,9}\s+\d{1,2},?\s+\d{4})"
)

_AMT_PAT = r"(?:Rs\.?|INR|₹|\$)?\s*(-?\s*[\d,]+(?:\.\d{1,2})?)"


def _match_first(text: str, patterns: List[str]) -> Tuple[Optional[str], Optional[str]]:
    for pat in patterns:
        m = re.search(pat, text, re.IGNORECASE | re.MULTILINE)
        if m:
            val = m.group(1).strip()
            snippet = re.sub(r"\s+", " ", m.group(0)).strip()[:120]
            if val:
                return val, snippet
    return None, None


def _match_amount(text: str, patterns: List[str]) -> Tuple[Optional[float], Optional[str]]:
    raw, snippet = _match_first(text, patterns)
    if raw is None:
        return None, None
    dec = to_money(raw)
    return (float(dec), snippet) if dec is not None else (None, None)


def _extract_vendor(lines: List[str]) -> Tuple[Optional[str], Optional[str]]:
    for line in lines[:8]:
        low = line.strip().lower()
        if not low or low in _HEADER_SKIP:
            continue
        if re.match(r"^(gstin|invoice|bill to|billed to|date|phone|email|http)", low):
            continue
        return line.strip()[:120], line.strip()[:120]
    return None, None


def _extract_vendor_gstin(text: str) -> Tuple[Optional[str], Optional[str]]:
    # Prefer the first GSTIN that is NOT explicitly labelled "Buyer GSTIN" or after "Bill To"
    bill_to_idx = re.search(r"\b(?:Bill(?:ed)?\s+To)\b", text, re.IGNORECASE)
    prefix = text[: bill_to_idx.start()] if bill_to_idx else text
    m = re.search(r"\b(\d{2}[A-Z]{5}\d{4}[A-Z][1-9A-Z]Z[0-9A-Z])\b", prefix)
    if m:
        return m.group(1), f"GSTIN {m.group(1)}"
    return None, None


def _extract_lines(lines: List[str]) -> List[ExtractedLine]:
    """Parse common tabular line-item blocks:
    - Multi-line cells (PyMuPDF HTML tables emit one line per cell: #, desc, qty, rate, amount)
    - Single-line rows ('1  Item desc  10  8,500.00  85,000.00')
    """
    items: List[ExtractedLine] = []
    # Find table header
    start_idx = None
    for i, ln in enumerate(lines):
        if ln.strip().lower() in {"#", "sl", "no", "s.no", "sr", "sr."}:
            window = " ".join(lines[i : i + 6]).lower()
            if any(k in window for k in ("description", "item", "service")) and any(
                k in window for k in ("amount", "total")
            ):
                # Advance past header tokens (usually 5 tokens: #, desc, qty, rate, amount)
                j = i + 1
                while j < min(i + 8, len(lines)) and not re.fullmatch(r"\d+", lines[j].strip()):
                    j += 1
                start_idx = j
                break

    if start_idx is not None:
        i = start_idx
        while i + 4 < len(lines):
            if not re.fullmatch(r"\d{1,2}", lines[i].strip()):
                break
            line_no = int(lines[i].strip())
            desc = lines[i + 1].strip()
            qty_raw = re.sub(r"[^0-9.]", "", lines[i + 2].strip().split()[0]) if lines[i + 2].strip() else ""
            rate_dec = to_money(lines[i + 3])
            amt_dec = to_money(lines[i + 4])
            if desc and amt_dec is not None and qty_raw:
                try:
                    qty = float(qty_raw)
                except ValueError:
                    qty = None
                items.append(
                    ExtractedLine(
                        line_no=line_no,
                        description=desc[:200],
                        quantity=qty,
                        unit_price=float(rate_dec) if rate_dec is not None else None,
                        amount=float(amt_dec),
                    )
                )
                i += 5
            else:
                break

    if not items:
        # Fallback: single-line OCR / plain-text rows like "1 Freight Delhi 1 48,000.00 48,000.00"
        row_re = re.compile(
            r"^\s*(\d{1,2})\s+(.+?)\s+(\d+(?:\.\d+)?)\s+([\d,]+\.\d{2})\s+([\d,]+\.\d{2})\s*$"
        )
        for ln in lines:
            m = row_re.match(ln)
            if m:
                rate_dec = to_money(m.group(4))
                amt_dec = to_money(m.group(5))
                if amt_dec is not None:
                    items.append(
                        ExtractedLine(
                            line_no=int(m.group(1)),
                            description=m.group(2).strip()[:200],
                            quantity=float(m.group(3)),
                            unit_price=float(rate_dec) if rate_dec is not None else None,
                            amount=float(amt_dec),
                        )
                    )
    return items


def extract_with_rules(raw_text: str) -> ExtractedInvoice:
    text = normalize_text(raw_text)
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    evidence: Dict[str, str] = {}
    confidence: Dict[str, float] = {}

    vendor, ev = _extract_vendor(lines)
    if vendor:
        evidence["vendor_name"] = ev
        confidence["vendor_name"] = 0.88

    gstin, ev = _extract_vendor_gstin(text)
    if gstin:
        evidence["vendor_gstin"] = ev
        confidence["vendor_gstin"] = 0.98

    inv_no, ev = _match_first(
        text,
        [
            r"Invoice\s*(?:No\.?|Number|#)\s*[:\-]?\s*\n?\s*([A-Z0-9][A-Z0-9/\- ]{1,28})",
            r"Bill\s*(?:No\.?|Number|#)\s*[:\-]?\s*\n?\s*([A-Z0-9][A-Z0-9/\- ]{1,28})",
            r"Document\s*(?:No\.?|Number)\s*[:\-]?\s*\n?\s*([A-Z0-9][A-Z0-9/\- ]{1,28})",
        ],
    )
    if inv_no:
        # Guard against accidentally capturing a subsequent label if the field was blank
        inv_no = inv_no.splitlines()[0].strip()
        if re.match(r"^(date|due|po|bill|total|invoice\s+date)", inv_no, re.IGNORECASE):
            inv_no = None
        else:
            evidence["invoice_number"] = ev
            confidence["invoice_number"] = 0.95

    inv_date, ev = _match_first(
        text,
        [
            rf"Invoice\s*Date\s*[:#\-]?\s*\n?\s*{_DATE_PAT}",
            rf"\bDated\s*[:#\-]?\s*\n?\s*{_DATE_PAT}",
            rf"(?<!Due\s)\bDate\s*[:#\-]?\s*\n?\s*{_DATE_PAT}",
        ],
    )
    if inv_date:
        evidence["invoice_date"] = ev
        confidence["invoice_date"] = 0.95

    due_date, ev = _match_first(
        text,
        [
            rf"Due\s*Date\s*[:#\-]?\s*\n?\s*{_DATE_PAT}",
            rf"Payment\s*Due\s*[:#\-]?\s*\n?\s*{_DATE_PAT}",
        ],
    )
    if due_date:
        evidence["due_date"] = ev
        confidence["due_date"] = 0.95

    po_number, ev = _match_first(
        text,
        [
            r"(?:Your\s+)?(?:PO|P\.O\.|Purchase\s+Order)\s*(?:No\.?|Number|Ref\.?|#)?\s*[:\-]?\s*\n?\s*(PO[\s\-/]?[A-Z0-9\-/]+)",
            r"\b(PO-\d{4}-\d{2,6})\b",
        ],
    )
    if po_number:
        po_number = po_number.splitlines()[0].strip()
        evidence["po_number"] = ev
        confidence["po_number"] = 0.96

    subtotal, ev = _match_amount(
        text,
        [
            rf"Sub[\s\-]*Total\s*[:\-]?\s*\n?\s*{_AMT_PAT}",
            rf"Taxable\s*(?:Value|Amount)\s*[:\-]?\s*\n?\s*{_AMT_PAT}",
        ],
    )
    if subtotal is not None:
        evidence["subtotal"] = ev
        confidence["subtotal"] = 0.94

    discount, ev = _match_amount(
        text,
        [
            rf"Discount\s*[:\-]?\s*\n?\s*{_AMT_PAT}",
        ],
    )
    if discount is not None:
        discount = abs(discount)
        evidence["discount"] = ev
        confidence["discount"] = 0.92

    cgst, ev_c = _match_amount(
        text,
        [rf"CGST\s*(?:@?\s*\d+(?:\.\d+)?%)?\s*[:\-]?\s*\n?\s*{_AMT_PAT}"],
    )
    if cgst is not None:
        evidence["cgst"] = ev_c

    sgst, ev_s = _match_amount(
        text,
        [rf"SGST\s*(?:@?\s*\d+(?:\.\d+)?%)?\s*[:\-]?\s*\n?\s*{_AMT_PAT}"],
    )
    if sgst is not None:
        evidence["sgst"] = ev_s

    igst, ev_i = _match_amount(
        text,
        [rf"IGST\s*(?:@?\s*\d+(?:\.\d+)?%)?\s*[:\-]?\s*\n?\s*{_AMT_PAT}"],
    )
    if igst is not None:
        evidence["igst"] = ev_i

    tax_inclusive = bool(re.search(r"inclusive\s+of\s+(?:gst|tax)|gst\s+@?\d+%\s+included", text, re.IGNORECASE))

    tax_total: Optional[float] = None
    parts = [x for x in (cgst, sgst, igst) if x is not None]
    if parts:
        tax_total = round(sum(parts), 2)
        evidence["tax_total"] = " + ".join(
            k.upper() for k, v in (("cgst", cgst), ("sgst", sgst), ("igst", igst)) if v is not None
        )
        confidence["tax_total"] = 0.95
    else:
        tax_total, ev_t = _match_amount(
            text,
            [
                rf"Total\s*Tax\s*[:\-]?\s*\n?\s*{_AMT_PAT}",
                rf"GST\s*(?:@\s*\d+(?:\.\d+)?%\s*(?:included\s+in\s+above)?)?\s*[:\-]\s*\n?\s*{_AMT_PAT}",
                rf"Tax\s*Amount\s*[:\-]?\s*\n?\s*{_AMT_PAT}",
            ],
        )
        if tax_total is not None:
            evidence["tax_total"] = ev_t
            confidence["tax_total"] = 0.90

    round_off, ev_r = _match_amount(
        text,
        [rf"Round[\s\-]*off\s*[:\-]?\s*\n?\s*{_AMT_PAT}"],
    )
    if round_off is not None:
        evidence["round_off"] = ev_r

    total, ev_tot = _match_amount(
        text,
        [
            rf"Grand\s*Total\s*(?:\([A-Z]{{3}}\))?\s*[:\-]?\s*\n?\s*{_AMT_PAT}",
            rf"Total\s*Amount\s*\n?\s*Payable\s*(?:\([A-Z]{{3}}\))?\s*[:\-]?\s*\n?\s*{_AMT_PAT}",
            rf"Total\s*Amount\s*(?:\([A-Z]{{3}}\))?\s*[:\-]?\s*\n?\s*{_AMT_PAT}",
            rf"Total\s*\(inclusive\s+of\s+(?:GST|tax)\)\s*[:\-]?\s*\n?\s*{_AMT_PAT}",
            rf"Balance\s*Due\s*[:\-]?\s*\n?\s*{_AMT_PAT}",
            rf"Amount\s*Due\s*[:\-]?\s*\n?\s*{_AMT_PAT}",
            rf"^\s*Total\s*[:\-]?\s*{_AMT_PAT}\s*$",
        ],
    )
    if total is not None:
        evidence["total"] = ev_tot
        confidence["total"] = 0.95

    line_items = _extract_lines(lines)

    return ExtractedInvoice(
        vendor_name=vendor,
        vendor_gstin=gstin,
        invoice_number=inv_no,
        invoice_date=inv_date,
        due_date=due_date,
        po_number=po_number,
        currency="INR",
        subtotal=subtotal,
        discount=discount,
        cgst=cgst,
        sgst=sgst,
        igst=igst,
        tax_total=tax_total,
        round_off=round_off,
        total=total,
        tax_inclusive=tax_inclusive,
        line_items=line_items,
        evidence=evidence,
        confidence=confidence,
    )
