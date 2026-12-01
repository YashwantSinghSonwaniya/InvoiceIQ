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
    - Multi-line cells emitted by PyMuPDF HTML/Invoiceo tables (both 5-column
      '#, Description, Qty, Rate, Amount' and 8-column Invoiceo
      '#, ITEM, HSN/SAC, QTY, RATE, DISC., TAXABLE, AMOUNT' layouts)
    - Single-line rows ('1  Item desc  10  8,500.00  85,000.00')
    """
    items: List[ExtractedLine] = []
    start_idx = None
    header_tokens: List[str] = []

    for i, ln in enumerate(lines):
        if ln.strip().lower() in {"#", "sl", "no", "s.no", "sr", "sr."}:
            window = " ".join(lines[i : i + 9]).lower()
            if any(k in window for k in ("description", "item", "service")) and any(
                k in window for k in ("amount", "total")
            ):
                j = i + 1
                while j < min(i + 10, len(lines)) and not re.fullmatch(r"1", lines[j].strip()):
                    header_tokens.append(lines[j].strip().lower())
                    j += 1
                if j < len(lines) and lines[j].strip() == "1":
                    start_idx = j
                break

    _STOP_RE = re.compile(
        r"^(?:amount\s+in\s+words|sub[\s\-]*total|taxable|discount|cgst|sgst|igst|grand\s+total|total|payment\s+terms|notes)\b",
        re.IGNORECASE,
    )

    if start_idx is not None:
        # Collect rows by detecting sequential line numbers (1, 2, 3...)
        i = start_idx
        expected_no = 1
        while i < len(lines):
            if _STOP_RE.match(lines[i].strip()):
                break
            if lines[i].strip() != str(expected_no):
                break
            # Find where next row or table footer starts
            j = i + 1
            while j < len(lines) and j < i + 12:
                tok = lines[j].strip()
                if _STOP_RE.match(tok) or tok == str(expected_no + 1):
                    break
                j += 1
            row_cells = [lines[k].strip() for k in range(i + 1, j)]
            if len(row_cells) >= 4:
                desc = row_cells[0]
                # Remove trailing standalone '-' merged from HSN/SAC column (e.g. "oil, 15 L tin -")
                desc = re.sub(r"\s+-\s*$", "", desc).strip()
                # Find quantity cell (number optionally followed by unit like '10 PAC', '40 BAG', '20')
                qty = None
                qty_idx = None
                for idx, cell in enumerate(row_cells[1:], start=1):
                    m_qty = re.fullmatch(r"(\d+(?:\.\d+)?)\s*(?:[A-Za-z]{1,6})?", cell)
                    if m_qty:
                        qty = float(m_qty.group(1))
                        qty_idx = idx
                        break
                # Collect money cells after qty (skipping percentage cells like '2%')
                money_vals = []
                search_from = (qty_idx + 1) if qty_idx is not None else 1
                for cell in row_cells[search_from:]:
                    if "%" in cell or cell == "-":
                        continue
                    d = to_money(cell)
                    if d is not None:
                        money_vals.append(float(d))
                if desc and money_vals:
                    unit_price = money_vals[0] if len(money_vals) >= 2 else None
                    amount = money_vals[-1]
                    items.append(
                        ExtractedLine(
                            line_no=expected_no,
                            description=desc[:200],
                            quantity=qty,
                            unit_price=unit_price,
                            amount=amount,
                        )
                    )
            expected_no += 1
            i = j

    if not items:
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
        ],
    )
    taxable_amount, ev_taxable = _match_amount(
        text,
        [
            rf"Taxable[ \t]+(?:Value|Amount)\s*[:\-]?\s*\n?\s*{_AMT_PAT}",
        ],
    )
    if subtotal is None and taxable_amount is not None:
        subtotal, ev = taxable_amount, ev_taxable
    if subtotal is not None:
        evidence["subtotal"] = ev
        confidence["subtotal"] = 0.94
    if taxable_amount is not None:
        evidence["taxable_amount"] = ev_taxable
        confidence["taxable_amount"] = 0.94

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
        taxable_amount=taxable_amount,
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
