"""Deterministic money / text normalisation helpers (no floats for money)."""
from __future__ import annotations

import re
import unicodedata
from datetime import date
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Optional

from dateutil import parser as date_parser

CENT = Decimal("0.01")


def to_money(value) -> Optional[Decimal]:
    """Parse '₹1,01,800.00', 'Rs. 2,000', '- 1,130.00', 1234.5 -> Decimal('...').
    Returns None when the value is absent or unparseable."""
    if value is None:
        return None
    if isinstance(value, Decimal):
        return value.quantize(CENT, ROUND_HALF_UP)
    if isinstance(value, (int, float)):
        return Decimal(str(value)).quantize(CENT, ROUND_HALF_UP)
    text = str(value).strip()
    if not text:
        return None
    negative = text.startswith("-") or text.startswith("(")
    cleaned = re.sub(r"(?i)(rs\.?|inr|₹|\$|,|\s|\(|\)|-)", "", text)
    if not re.fullmatch(r"\d+(\.\d+)?", cleaned):
        return None
    try:
        amount = Decimal(cleaned).quantize(CENT, ROUND_HALF_UP)
    except InvalidOperation:
        return None
    return -amount if negative else amount


def money_str(value: Optional[Decimal]) -> str:
    """Indian-format display string, e.g. 233050 -> '₹2,33,050.00'."""
    if value is None:
        return "—"
    value = Decimal(value).quantize(CENT, ROUND_HALF_UP)
    sign = "-" if value < 0 else ""
    integer, frac = f"{abs(value):.2f}".split(".")
    if len(integer) > 3:
        head, tail = integer[:-3], integer[-3:]
        groups = []
        while len(head) > 2:
            groups.insert(0, head[-2:])
            head = head[:-2]
        if head:
            groups.insert(0, head)
        integer = ",".join(groups + [tail])
    return f"{sign}₹{integer}.{frac}"


def parse_date(value) -> Optional[date]:
    if value is None:
        return None
    if isinstance(value, date):
        return value
    text = str(value).strip()
    if not text:
        return None
    try:
        iso = re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})", text)
        if iso:
            return date(int(iso[1]), int(iso[2]), int(iso[3]))
        return date_parser.parse(text, dayfirst=True, fuzzy=False).date()
    except (ValueError, OverflowError, TypeError):
        return None


def normalize_invoice_number(value: Optional[str]) -> Optional[str]:
    """'INV 2026 0042', 'inv-2026-0042', 'INV/2026/0042' -> 'INV20260042'."""
    if not value:
        return None
    norm = re.sub(r"[^A-Za-z0-9]", "", str(value)).upper()
    return norm or None


def normalize_po_number(value: Optional[str]) -> Optional[str]:
    if not value:
        return None
    return re.sub(r"[^A-Za-z0-9]", "", str(value)).upper() or None


_COMPANY_SUFFIXES = r"\b(private|pvt|limited|ltd|llp|inc|incorporated|co|company|corp|corporation|plc|the)\b"


def normalize_text(value: Optional[str]) -> str:
    """Normalize unicode ligatures (e.g. 'oﬃce' -> 'office') and whitespace."""
    if not value:
        return ""
    return unicodedata.normalize("NFKC", str(value))


def normalize_company(value: Optional[str]) -> str:
    if not value:
        return ""
    text = normalize_text(value).lower().replace("&", " and ")
    text = re.sub(r"[^a-z0-9 ]", " ", text)
    text = re.sub(_COMPANY_SUFFIXES, " ", text)
    return re.sub(r"\s+", " ", text).strip()


GSTIN_RE = re.compile(r"^\d{2}[A-Z]{5}\d{4}[A-Z][1-9A-Z]Z[0-9A-Z]$")


def is_valid_gstin(value: Optional[str]) -> bool:
    return bool(value) and bool(GSTIN_RE.match(value.strip().upper()))


def digits_key(value: Decimal) -> str:
    """Canonical form used to check that a number literally appears in the document."""
    return f"{Decimal(value).quantize(CENT):.2f}"
