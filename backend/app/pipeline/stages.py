"""Deterministic AP processing stages (stages 1..12)."""
from __future__ import annotations

import difflib
import hashlib
import io
import re
import shutil
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import pymupdf
from PIL import Image

from app.config import (
    ARITHMETIC_TOLERANCE,
    DEFAULT_CURRENCY,
    MAX_PAGES,
    MAX_UPLOAD_BYTES,
    OCR_MIN_CHARS_PER_PAGE,
    OCR_MIN_CONFIDENCE,
    TOLERANCE_ABS,
    TOLERANCE_PCT,
    UPLOAD_DIR,
)
from app.extractors.llm import extract_with_llm, is_llm_configured
from app.extractors.regex import extract_with_rules
from app.models import Invoice, PurchaseOrder, Vendor
from app.normalize import (
    CENT,
    digits_key,
    is_valid_gstin,
    money_str,
    normalize_company,
    normalize_invoice_number,
    normalize_po_number,
    normalize_text,
    parse_date,
    to_money,
)
from app.pipeline.decision import evaluate_decision
from app.pipeline.types import PipelineContext, StageResult
from app.services.invoice_state import compute_po_balances
from app.storage import put_pdf

try:
    import pytesseract
except ImportError:
    pytesseract = None


def is_tesseract_available() -> bool:
    return bool(pytesseract is not None and shutil.which("tesseract"))


# ---------------------------------------------------------------------------
# Stage 1: Intake & File Validation
# ---------------------------------------------------------------------------
def stage_intake(ctx: PipelineContext, _db) -> StageResult:
    path = ctx.incoming_path
    if not path.exists():
        ctx.add_finding("R01", "fail", "FILE_INVALID", "Uploaded file could not be read.")
        return StageResult("failed", "Uploaded file missing", terminal=True)

    raw = path.read_bytes()
    ctx.file_size = len(raw)

    if ctx.file_size == 0:
        ctx.add_finding("R01", "fail", "FILE_INVALID", "File is empty (0 bytes).")
        return StageResult("failed", "Empty file (0 bytes)", terminal=True)

    if ctx.file_size > MAX_UPLOAD_BYTES:
        mb = MAX_UPLOAD_BYTES // (1024 * 1024)
        ctx.add_finding("R01", "fail", "FILE_INVALID", f"File exceeds maximum size of {mb} MB.")
        return StageResult("failed", f"File exceeds {mb} MB limit", terminal=True)

    if not raw.startswith(b"%PDF"):
        ctx.add_finding(
            "R01", "fail", "FILE_INVALID",
            "File is not a valid PDF (missing %PDF magic header)."
        )
        return StageResult("failed", "Invalid file format (not a PDF)", terminal=True)

    try:
        doc = pymupdf.open(stream=raw, filetype="pdf")
    except Exception as exc:
        ctx.add_finding("R01", "fail", "FILE_INVALID", f"PDF is corrupted or unreadable ({exc}).")
        return StageResult("failed", "Corrupt PDF document", terminal=True)

    if doc.is_encrypted:
        doc.close()
        ctx.add_finding("R01", "fail", "FILE_INVALID", "PDF is password-protected / encrypted.")
        return StageResult("failed", "Encrypted PDF not supported", terminal=True)

    ctx.page_count = doc.page_count
    doc.close()

    if ctx.page_count == 0 or ctx.page_count > MAX_PAGES:
        ctx.add_finding(
            "R01", "fail", "FILE_INVALID",
            f"PDF page count ({ctx.page_count}) must be between 1 and {MAX_PAGES}."
        )
        return StageResult("failed", f"Unsupported page count ({ctx.page_count})", terminal=True)

    sha = hashlib.sha256(raw).hexdigest()
    ctx.file_sha256 = sha
    stored = UPLOAD_DIR / f"{sha}.pdf"
    if not stored.exists():
        stored.write_bytes(raw)
    ctx.stored_path = stored

    storage_ref, storage_backend, storage_warn = put_pdf(sha, raw, local_path=stored)
    ctx.stored_ref = storage_ref

    details = {
        "filename": ctx.filename_original,
        "sha256": sha[:16] + "…",
        "pages": ctx.page_count,
        "size_kb": round(ctx.file_size / 1024, 1),
        "storage_backend": storage_backend,
    }
    if storage_warn:
        details["storage_note"] = storage_warn

    return StageResult(
        "warning" if storage_warn else "passed",
        f"Valid PDF ({ctx.page_count} page{'s' if ctx.page_count != 1 else ''}, "
        f"{ctx.file_size / 1024:.1f} KB, stored via {storage_backend.upper()})",
        details=details,
    )


# ---------------------------------------------------------------------------
# Stage 2: Text Extraction / OCR
# ---------------------------------------------------------------------------
def stage_text_layer(ctx: PipelineContext, _db) -> StageResult:
    doc = pymupdf.open(ctx.stored_path)
    pages_text = [normalize_text(page.get_text("text")) for page in doc]
    combined = "\n".join(pages_text).strip()
    avg_chars = len(combined) / max(len(pages_text), 1)
    ctx.ocr_available = is_tesseract_available()

    if avg_chars >= OCR_MIN_CHARS_PER_PAGE:
        doc.close()
        ctx.raw_text = combined
        ctx.source_type = "text"
        return StageResult(
            "passed",
            f"Machine-readable text layer extracted ({len(combined)} chars)",
            details={
                "source_type": "text",
                "characters": len(combined),
                "avg_chars_per_page": round(avg_chars, 1),
            },
        )

    # Scanned / image-only PDF: render pages as compact 180 DPI JPEGs for OCR / Vision LLM
    images: List[bytes] = []
    for page in doc[:3]:
        pix = page.get_pixmap(dpi=180)
        img = Image.open(io.BytesIO(pix.tobytes("png"))).convert("RGB")
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=85)
        images.append(buf.getvalue())
    doc.close()
    ctx.page_images_png = images

    if ctx.ocr_available:
        ocr_chunks: List[str] = []
        confs: List[float] = []
        for img_bytes in images:
            img = Image.open(io.BytesIO(img_bytes))
            ocr_chunks.append(normalize_text(pytesseract.image_to_string(img)))
            data = pytesseract.image_to_data(img, output_type=pytesseract.Output.DICT)
            for c in data.get("conf", []):
                try:
                    val = float(c)
                    if val >= 0:
                        confs.append(val)
                except (ValueError, TypeError):
                    pass
        ctx.raw_text = "\n".join(ocr_chunks).strip()
        ctx.ocr_confidence = round(sum(confs) / len(confs), 1) if confs else 0.0
        ctx.source_type = "ocr"

        if ctx.ocr_confidence < OCR_MIN_CONFIDENCE:
            ctx.add_finding(
                "R09", "fail", "LOW_OCR_CONFIDENCE",
                f"Scanned PDF OCR confidence ({ctx.ocr_confidence:.1f}%) is below threshold ({OCR_MIN_CONFIDENCE:.0f}%)."
            )
            return StageResult(
                "warning",
                f"Scanned PDF — OCR completed with low confidence ({ctx.ocr_confidence:.1f}%)",
                details={
                    "source_type": "ocr",
                    "ocr_confidence": ctx.ocr_confidence,
                    "characters": len(ctx.raw_text),
                },
            )

        ctx.add_finding(
            "W01", "warning", "SCANNED_OCR",
            f"Extracted via OCR (confidence {ctx.ocr_confidence:.1f}%)."
        )
        return StageResult(
            "warning",
            f"No text layer — scanned PDF extracted via OCR ({ctx.ocr_confidence:.1f}% confidence)",
            details={
                "source_type": "ocr",
                "ocr_confidence": ctx.ocr_confidence,
                "characters": len(ctx.raw_text),
            },
        )

    # Tesseract not installed: if Gemini Vision is configured, defer reading to Stage 3
    if is_llm_configured():
        ctx.source_type = "vision"
        ctx.add_finding(
            "W01", "warning", "SCANNED_VISION",
            "Scanned image-only PDF read via multimodal Vision LLM."
        )
        return StageResult(
            "warning",
            "No text layer — routed to Vision LLM for scanned document reading",
            details={
                "source_type": "vision",
                "rendered_pages": len(images),
                "tesseract_installed": False,
            },
        )

    # Neither text layer nor OCR/Vision available -> safe human review
    ctx.source_type = "ocr"
    ctx.add_finding(
        "R09", "fail", "UNREADABLE_SCANNED_PDF",
        "Scanned PDF has no embedded text layer and neither Tesseract OCR nor a Vision LLM key is configured."
    )
    return StageResult(
        "failed",
        "Scanned PDF unreadable (no text layer; configure Tesseract or GEMINI_API_KEY)",
        details={"source_type": "ocr", "characters": 0, "tesseract_installed": False},
        terminal=True,
    )


# ---------------------------------------------------------------------------
# Stage 3: Structured Data Extraction (LLM primary + deterministic regex cross-check)
# ---------------------------------------------------------------------------
def stage_extract(ctx: PipelineContext, db) -> StageResult:
    rules_res = extract_with_rules(ctx.raw_text) if ctx.raw_text else None
    ctx.rules_extracted = rules_res

    llm_res, llm_err = extract_with_llm(
        raw_text=ctx.raw_text,
        page_images_png=ctx.page_images_png if ctx.source_type in ("ocr", "vision") else None,
        file_sha256=ctx.file_sha256,
        db=db,
    )

    if llm_res is not None:
        ctx.extracted = llm_res
        ctx.extraction_method = "llm"
        # Cross-check LLM total against deterministic regex total when both exist
        if (
            rules_res is not None
            and rules_res.total is not None
            and llm_res.total is not None
            and abs(Decimal(str(rules_res.total)) - Decimal(str(llm_res.total))) > ARITHMETIC_TOLERANCE
        ):
            ctx.add_finding(
                "R09", "fail", "EXTRACTOR_DISAGREEMENT",
                f"LLM total ({money_str(Decimal(str(llm_res.total)))}) disagrees with rule-based "
                f"parser ({money_str(Decimal(str(rules_res.total)))})."
            )
            return StageResult(
                "warning",
                "AI extraction succeeded but disagreed with rule-based cross-check",
                details={
                    "method": "llm",
                    "llm_total": llm_res.total,
                    "rules_total": rules_res.total,
                    "fields_extracted": _populated_fields(llm_res),
                    "evidence": llm_res.evidence,
                },
            )
        return StageResult(
            "passed",
            f"Extracted {len(_populated_fields(llm_res))} fields + {len(llm_res.line_items)} line items via AI (schema-validated)",
            details={
                "method": "llm",
                "fields_extracted": _populated_fields(llm_res),
                "line_items_count": len(llm_res.line_items),
                "evidence": llm_res.evidence,
            },
        )

    # Fallback to deterministic rule-based extractor
    if rules_res is not None:
        ctx.extracted = rules_res
        ctx.extraction_method = "rules"
        reason = "LLM not configured" if not is_llm_configured() else f"LLM fallback ({llm_err})"
        status = "passed" if not is_llm_configured() else "warning"
        if is_llm_configured():
            ctx.add_finding("W02", "warning", "LLM_FALLBACK", f"Used rule-based extractor fallback ({llm_err}).")
        return StageResult(
            status,
            f"Extracted {len(_populated_fields(rules_res))} fields + {len(rules_res.line_items)} line items via deterministic parser",
            details={
                "method": "rules",
                "note": reason,
                "fields_extracted": _populated_fields(rules_res),
                "line_items_count": len(rules_res.line_items),
                "evidence": rules_res.evidence,
            },
        )

    ctx.extraction_method = "none"
    err_detail = llm_err or "No text or Vision AI extraction succeeded"
    ctx.add_finding(
        "R09",
        "fail",
        "EXTRACTION_FAILED",
        f"Document extraction failed ({err_detail}). Routed to human review — please retry or inspect the PDF manually.",
        {"source_type": ctx.source_type, "llm_error": llm_err},
    )
    return StageResult(
        "failed",
        f"Extraction failed — {err_detail[:120]}",
        details={"method": "none", "source_type": ctx.source_type, "llm_error": llm_err},
        terminal=True,
    )


def _populated_fields(ext) -> List[str]:
    keys = [
        "vendor_name", "vendor_gstin", "invoice_number", "invoice_date",
        "due_date", "po_number", "subtotal", "discount", "tax_total", "total",
    ]
    return [k for k in keys if getattr(ext, k, None) is not None]


# ---------------------------------------------------------------------------
# Stage 4: Data Normalization
# ---------------------------------------------------------------------------
def stage_normalize(ctx: PipelineContext, _db) -> StageResult:
    ext = ctx.extracted
    if ext is None:
        return StageResult("skipped", "Skipped — no extracted data")

    norm = ctx.normalized
    norm.vendor_name = normalize_text(ext.vendor_name).strip() if ext.vendor_name else None
    norm.vendor_gstin = ext.vendor_gstin.strip().upper() if ext.vendor_gstin else None
    norm.invoice_number = normalize_text(ext.invoice_number).strip() if ext.invoice_number else None
    norm.invoice_number_norm = normalize_invoice_number(norm.invoice_number)
    norm.invoice_date = parse_date(ext.invoice_date)
    norm.due_date = parse_date(ext.due_date)
    norm.po_number = normalize_text(ext.po_number).strip() if ext.po_number else None
    norm.po_number_norm = normalize_po_number(norm.po_number)
    raw_cur = (ext.currency or DEFAULT_CURRENCY).strip().upper()
    if raw_cur in {"RS", "RS.", "₹", "RUPEES", "INR"}:
        norm.currency = "INR"
    else:
        norm.currency = raw_cur[:8] or DEFAULT_CURRENCY
    norm.subtotal = to_money(ext.subtotal)
    norm.discount = to_money(ext.discount) or Decimal("0.00")
    norm.taxable_amount = to_money(ext.taxable_amount)
    if norm.taxable_amount is None and norm.subtotal is not None:
        norm.taxable_amount = (norm.subtotal - norm.discount).quantize(CENT)
    norm.cgst = to_money(ext.cgst)
    norm.sgst = to_money(ext.sgst)
    norm.igst = to_money(ext.igst)
    norm.tax_total = to_money(ext.tax_total) or Decimal("0.00")
    norm.round_off = to_money(ext.round_off) or Decimal("0.00")
    norm.total = to_money(ext.total)
    norm.tax_inclusive = bool(ext.tax_inclusive)

    norm.line_items = [
        {
            "line_no": li.line_no,
            "description": normalize_text(li.description).strip(),
            "quantity": li.quantity,
            "unit_price": str(to_money(li.unit_price)) if li.unit_price is not None else None,
            "amount": str(to_money(li.amount)) if li.amount is not None else None,
        }
        for li in ext.line_items
    ]

    unparsed = []
    if ext.invoice_date and norm.invoice_date is None:
        unparsed.append(f"invoice_date='{ext.invoice_date}'")
    if ext.due_date and norm.due_date is None:
        unparsed.append(f"due_date='{ext.due_date}'")

    summary = (
        f"Normalized to ISO dates & Decimal({norm.currency}): "
        f"{norm.vendor_name or '—'} · {norm.invoice_number or '—'} · {money_str(norm.total)}"
    )
    return StageResult(
        "warning" if unparsed else "passed",
        summary,
        details={
            "vendor_name": norm.vendor_name,
            "vendor_gstin": norm.vendor_gstin,
            "invoice_number": norm.invoice_number,
            "invoice_number_norm": norm.invoice_number_norm,
            "invoice_date": norm.invoice_date.isoformat() if norm.invoice_date else None,
            "due_date": norm.due_date.isoformat() if norm.due_date else None,
            "po_number": norm.po_number,
            "subtotal": str(norm.subtotal) if norm.subtotal is not None else None,
            "discount": str(norm.discount),
            "taxable_amount": str(norm.taxable_amount) if norm.taxable_amount is not None else None,
            "tax_total": str(norm.tax_total),
            "tax_inclusive": norm.tax_inclusive,
            "total": str(norm.total) if norm.total is not None else None,
            "unparsed_fields": unparsed,
        },
    )


# ---------------------------------------------------------------------------
# Stage 5: Field, Arithmetic & Grounding Validation
# ---------------------------------------------------------------------------
def _number_grounded_in_text(amount: Decimal, raw_text: str) -> bool:
    """Verify an LLM-extracted amount literally appears in the source document text."""
    if not raw_text:
        return True  # vision-only mode without OCR text
    nums = re.findall(r"\d[\d,]*(?:\.\d{1,2})?", raw_text)
    target = digits_key(amount)
    for token in nums:
        d = to_money(token)
        if d is not None and digits_key(d) == target:
            return True
    return False


def stage_validate(ctx: PipelineContext, _db) -> StageResult:
    norm = ctx.normalized
    checks: List[Dict[str, Any]] = []
    hard_fails = 0
    warns = 0

    # 1. Required fields
    missing = []
    if not norm.vendor_name:
        missing.append("vendor name")
    if not norm.invoice_number:
        missing.append("invoice number")
    if norm.total is None or norm.total <= 0:
        missing.append("invoice total")

    if missing:
        hard_fails += 1
        msg = f"Missing required field(s): {', '.join(missing)}. Request a corrected invoice from the vendor."
        ctx.add_finding("R04", "fail", "CRITICAL_MISSING", msg, {"missing": missing})
        checks.append({"check": "Required fields", "status": "fail", "detail": ", ".join(missing)})
    else:
        checks.append({"check": "Required fields", "status": "pass", "detail": "Vendor, invoice number, and total present"})

    # 2. Arithmetic reconciliation
    if norm.total is not None and norm.subtotal is not None:
        if norm.tax_inclusive:
            expected = (norm.subtotal - norm.discount + norm.round_off).quantize(CENT)
            formula = f"subtotal ({money_str(norm.subtotal)}) − discount ({money_str(norm.discount)}) [tax inclusive]"
        else:
            expected = (norm.subtotal - norm.discount + norm.tax_total + norm.round_off).quantize(CENT)
            formula = (
                f"subtotal ({money_str(norm.subtotal)}) − discount ({money_str(norm.discount)}) "
                f"+ tax ({money_str(norm.tax_total)})"
            )
        diff = abs(expected - norm.total)
        if diff > ARITHMETIC_TOLERANCE:
            hard_fails += 1
            msg = (
                f"Arithmetic mismatch: {formula} = {money_str(expected)}, "
                f"but invoice states {money_str(norm.total)} (Δ {money_str(diff)})."
            )
            ctx.add_finding("R05", "fail", "MATH_MISMATCH", msg, {"expected": str(expected), "stated": str(norm.total)})
            checks.append({"check": "Total arithmetic", "status": "fail", "detail": f"Δ {money_str(diff)}"})
        else:
            checks.append({"check": "Total arithmetic", "status": "pass", "detail": f"{money_str(expected)} ≈ {money_str(norm.total)}"})

    # 3. Line-item sum check (compare against subtotal OR post-discount taxable_amount)
    if norm.line_items and (norm.subtotal is not None or norm.taxable_amount is not None):
        line_amts = [to_money(li["amount"]) for li in norm.line_items if li.get("amount") is not None]
        if len(line_amts) == len(norm.line_items) and line_amts:
            line_sum = sum(line_amts, Decimal("0.00"))
            matches_subtotal = norm.subtotal is not None and abs(line_sum - norm.subtotal) <= ARITHMETIC_TOLERANCE
            matches_taxable = (
                norm.taxable_amount is not None
                and abs(line_sum - norm.taxable_amount) <= ARITHMETIC_TOLERANCE
            )
            if not (matches_subtotal or matches_taxable):
                warns += 1
                target_lbl = (
                    f"subtotal {money_str(norm.subtotal)} / taxable {money_str(norm.taxable_amount)}"
                    if norm.taxable_amount is not None and norm.taxable_amount != norm.subtotal
                    else f"subtotal {money_str(norm.subtotal)}"
                )
                msg = f"Line items sum to {money_str(line_sum)} vs {target_lbl}."
                ctx.add_finding("W03", "warning", "LINE_SUM_VARIANCE", msg)
                checks.append({"check": "Line-item sum", "status": "warning", "detail": msg})
            else:
                matched_lbl = "taxable amount" if (matches_taxable and not matches_subtotal) else "subtotal"
                checks.append({
                    "check": "Line-item sum",
                    "status": "pass",
                    "detail": f"{len(line_amts)} lines = {money_str(line_sum)} (matches {matched_lbl})",
                })

    # 4. Date & payment-terms sanity (never mutates extracted dates)
    stated_terms_days: Optional[int] = None
    if ctx.raw_text:
        m_terms = re.search(
            r"(?:payment\s+(?:within|terms\s*[:\-]?)|net)\s*(\d{1,3})\s*days",
            ctx.raw_text,
            re.IGNORECASE,
        )
        if m_terms:
            stated_terms_days = int(m_terms.group(1))

    if norm.invoice_date and norm.due_date:
        delta_days = (norm.due_date - norm.invoice_date).days
        if delta_days < 0:
            hard_fails += 1
            msg = f"Due date ({norm.due_date}) is earlier than invoice date ({norm.invoice_date}). Verify invoice dates."
            ctx.add_finding("R09", "fail", "DATE_TERMS_CONFLICT", msg)
            checks.append({"check": "Date & terms", "status": "fail", "detail": "Due date < invoice date"})
        elif delta_days > 365:
            hard_fails += 1
            terms_note = (
                f" — conflicts with stated payment terms ({stated_terms_days} days)"
                if stated_terms_days is not None
                else ""
            )
            msg = (
                f"Unusual payment period: due date ({norm.due_date}) is {delta_days} days after "
                f"invoice date ({norm.invoice_date}){terms_note}. Human review recommended."
            )
            ctx.add_finding("R09", "fail", "DATE_TERMS_CONFLICT", msg, {
                "invoice_date": norm.invoice_date.isoformat(),
                "due_date": norm.due_date.isoformat(),
                "delta_days": delta_days,
                "stated_terms_days": stated_terms_days,
            })
            checks.append({
                "check": "Date & terms",
                "status": "fail",
                "detail": f"{delta_days} days (>365d){terms_note}",
            })
        elif stated_terms_days is not None and abs(delta_days - stated_terms_days) > 30:
            warns += 1
            msg = (
                f"Due date ({norm.due_date}, {delta_days} days) differs from stated payment terms "
                f"({stated_terms_days} days)."
            )
            ctx.add_finding("W04", "warning", "PAYMENT_TERMS_CONFLICT", msg)
            checks.append({"check": "Date & terms", "status": "warning", "detail": msg})
        else:
            checks.append({
                "check": "Date & terms",
                "status": "pass",
                "detail": f"{norm.invoice_date} → {norm.due_date} ({delta_days} days)",
            })
    elif not norm.invoice_date:
        warns += 1
        ctx.add_finding("W04", "warning", "MISSING_INVOICE_DATE", "Invoice date not found.")
        checks.append({"check": "Date & terms", "status": "warning", "detail": "Invoice date missing"})

    # 5. GSTIN format
    if norm.vendor_gstin:
        if is_valid_gstin(norm.vendor_gstin):
            checks.append({"check": "GSTIN format", "status": "pass", "detail": norm.vendor_gstin})
        else:
            warns += 1
            ctx.add_finding("W05", "warning", "INVALID_GSTIN", f"Vendor GSTIN '{norm.vendor_gstin}' has invalid format.")
            checks.append({"check": "GSTIN format", "status": "warning", "detail": f"Invalid: {norm.vendor_gstin}"})

    # 6. LLM grounding check
    if ctx.extraction_method == "llm" and ctx.raw_text and norm.total is not None:
        if not _number_grounded_in_text(norm.total, ctx.raw_text):
            hard_fails += 1
            ctx.add_finding(
                "R09", "fail", "UNGROUNDED_AMOUNT",
                f"AI-extracted total ({money_str(norm.total)}) could not be grounded in source document text."
            )
            checks.append({"check": "AI grounding", "status": "fail", "detail": "Total not found in text"})
        else:
            checks.append({"check": "AI grounding", "status": "pass", "detail": "Extracted total verified in text"})

    status = "failed" if hard_fails else ("warning" if warns else "passed")
    summary = (
        f"{hard_fails} validation error(s) found"
        if hard_fails
        else (f"Passed with {warns} warning(s)" if warns else f"All {len(checks)} validation checks passed")
    )
    return StageResult(status, summary, details={"checks": checks})


# ---------------------------------------------------------------------------
# Stage 6: Duplicate Detection (3-layer)
# ---------------------------------------------------------------------------
def stage_duplicate(ctx: PipelineContext, db) -> StageResult:
    norm = ctx.normalized

    # Layer 1: Exact file SHA-256 fingerprint (catches renamed re-uploads)
    if ctx.file_sha256:
        by_hash = (
            db.query(Invoice)
            .filter(Invoice.file_sha256 == ctx.file_sha256, Invoice.is_archived == False)  # noqa: E712
            .order_by(Invoice.id.asc())
            .first()
        )
        if by_hash:
            ctx.duplicate_exact = {
                "layer": "file_sha256",
                "original_invoice_id": by_hash.id,
                "original_run_id": by_hash.run_id,
                "original_invoice_number": by_hash.invoice_number,
                "original_vendor": by_hash.vendor_name_raw,
                "original_status": by_hash.status,
                "original_created_at": by_hash.created_at.isoformat() if by_hash.created_at else None,
            }
            msg = (
                f"Duplicate file detected: identical PDF already processed as "
                f"{by_hash.invoice_number or 'Invoice #' + str(by_hash.id)} from {by_hash.vendor_name_raw} "
                f"(status: {by_hash.status}, run {by_hash.run_id[:8]}). Payment blocked to prevent double payment."
            )
            ctx.add_finding("R02", "fail", "DUPLICATE_EXACT", msg, ctx.duplicate_exact)
            return StageResult("failed", "Exact duplicate PDF detected (SHA-256 match)", details=ctx.duplicate_exact, terminal=True)

    # Layer 2: Normalized invoice number + vendor name/GSTIN
    if norm.invoice_number_norm:
        candidates = (
            db.query(Invoice)
            .filter(
                Invoice.invoice_number_norm == norm.invoice_number_norm,
                Invoice.is_archived == False,  # noqa: E712
                Invoice.is_duplicate == False,  # noqa: E712
            )
            .all()
        )
        norm_vendor = normalize_company(norm.vendor_name)
        for cand in candidates:
            same_vendor = (
                (norm.vendor_gstin and cand.vendor_gstin and norm.vendor_gstin == cand.vendor_gstin)
                or (norm_vendor and normalize_company(cand.vendor_name_raw) == norm_vendor)
            )
            if same_vendor:
                ctx.duplicate_exact = {
                    "layer": "normalized_vendor_and_number",
                    "original_invoice_id": cand.id,
                    "original_run_id": cand.run_id,
                    "original_invoice_number": cand.invoice_number,
                    "original_vendor": cand.vendor_name_raw,
                    "original_status": cand.status,
                    "original_created_at": cand.created_at.isoformat() if cand.created_at else None,
                }
                msg = (
                    f"Duplicate of invoice {cand.invoice_number} from {cand.vendor_name_raw} "
                    f"(matched normalized number '{norm.invoice_number_norm}', status: {cand.status}, "
                    f"run {cand.run_id[:8]}). Payment blocked to prevent double payment."
                )
                ctx.add_finding("R02", "fail", "DUPLICATE_EXACT", msg, ctx.duplicate_exact)
                return StageResult(
                    "failed",
                    f"Duplicate invoice detected ({cand.invoice_number})",
                    details=ctx.duplicate_exact,
                    terminal=True,
                )

    # Layer 3: Near-duplicate (same vendor + same total + same invoice_date, different number)
    if norm.total is not None and norm.invoice_date and norm.vendor_name:
        norm_vendor = normalize_company(norm.vendor_name)
        same_amt_date = (
            db.query(Invoice)
            .filter(
                Invoice.total == norm.total,
                Invoice.invoice_date == norm.invoice_date,
                Invoice.is_archived == False,  # noqa: E712
                Invoice.is_duplicate == False,  # noqa: E712
            )
            .all()
        )
        for cand in same_amt_date:
            if normalize_company(cand.vendor_name_raw) == norm_vendor:
                ctx.duplicate_near = {
                    "layer": "near_duplicate",
                    "original_invoice_id": cand.id,
                    "original_run_id": cand.run_id,
                    "original_invoice_number": cand.invoice_number,
                }
                msg = (
                    f"Possible duplicate of {cand.invoice_number}: same vendor, date ({norm.invoice_date}), "
                    f"and total ({money_str(norm.total)})."
                )
                ctx.add_finding("R10", "fail", "NEAR_DUPLICATE", msg, ctx.duplicate_near)
                return StageResult("warning", f"Possible duplicate of {cand.invoice_number}", details=ctx.duplicate_near)

    return StageResult("passed", "No duplicate invoice found (checked file hash, invoice #, and near-matches)")


# ---------------------------------------------------------------------------
# Stage 7: Approved Vendor Verification
# ---------------------------------------------------------------------------
def stage_vendor(ctx: PipelineContext, db) -> StageResult:
    norm = ctx.normalized
    if not norm.vendor_name and not norm.vendor_gstin:
        ctx.vendor_match = {"matched": False, "raw_name": None, "status": "missing"}
        return StageResult("skipped", "Skipped — vendor name could not be extracted")

    vendors = db.query(Vendor).all()

    matched: Optional[Vendor] = None
    method = "none"
    score = 0.0

    # 1. GSTIN exact match
    if norm.vendor_gstin:
        for v in vendors:
            if v.gstin and v.gstin.upper() == norm.vendor_gstin:
                matched, method, score = v, "gstin", 1.0
                break

    # 2. Normalized name / alias exact match
    target = normalize_company(norm.vendor_name)
    if matched is None and target:
        for v in vendors:
            names = [v.normalized_name] + [normalize_company(a) for a in (v.aliases or [])]
            if target in names:
                matched, method, score = v, "exact_name", 1.0
                break

    # 3. Fuzzy match
    if matched is None and target:
        best_v, best_score = None, 0.0
        for v in vendors:
            candidates = [v.normalized_name] + [normalize_company(a) for a in (v.aliases or [])]
            for c in candidates:
                s = difflib.SequenceMatcher(None, target, c).ratio()
                if s > best_score:
                    best_v, best_score = v, s
        if best_v is not None and best_score >= 0.75:
            matched, method, score = best_v, "fuzzy", round(best_score, 3)

    if matched is None:
        ctx.vendor_match = {"matched": False, "raw_name": norm.vendor_name, "status": "unapproved"}
        msg = f"Vendor '{norm.vendor_name or 'Unknown'}' is not on the approved vendor list. No PO lookup performed."
        ctx.add_finding("R03", "fail", "VENDOR_UNAPPROVED", msg, ctx.vendor_match)
        return StageResult("failed", f"Unapproved vendor: {norm.vendor_name or 'Unknown'}", details=ctx.vendor_match, terminal=True)

    ctx.vendor_match = {
        "matched": True,
        "vendor_id": matched.id,
        "vendor_name": matched.name,
        "gstin": matched.gstin,
        "status": matched.status,
        "match_method": method,
        "score": score,
    }

    if matched.status != "approved":
        msg = f"Vendor '{matched.name}' is currently '{matched.status}' and cannot be paid."
        ctx.add_finding("R03", "fail", "VENDOR_BLOCKED", msg, ctx.vendor_match)
        return StageResult("failed", f"Vendor '{matched.name}' is {matched.status}", details=ctx.vendor_match, terminal=True)

    if method == "fuzzy" and score < 0.88:
        ctx.add_finding(
            "R09", "fail", "FUZZY_VENDOR_LOW",
            f"Vendor '{norm.vendor_name}' only weakly matches '{matched.name}' ({score:.0%}). Verify vendor identity."
        )
        return StageResult("warning", f"Weak fuzzy match to {matched.name} ({score:.0%})", details=ctx.vendor_match)

    return StageResult(
        "passed",
        f"Approved vendor verified: {matched.name} (via {method})",
        details=ctx.vendor_match,
    )


# ---------------------------------------------------------------------------
# Stage 8: Purchase Order Identification (Explicit or Implied)
# ---------------------------------------------------------------------------
def stage_po_identify(ctx: PipelineContext, db) -> StageResult:
    if not ctx.vendor_match or not ctx.vendor_match.get("matched"):
        return StageResult("skipped", "Skipped — vendor not verified")

    vendor_id = ctx.vendor_match["vendor_id"]
    vendor_name = ctx.vendor_match["vendor_name"]
    norm = ctx.normalized

    # 1. Explicit PO reference on invoice
    if norm.po_number_norm:
        all_pos = db.query(PurchaseOrder).all()
        found = next((p for p in all_pos if normalize_po_number(p.po_number) == norm.po_number_norm), None)
        if found is None:
            ctx.po_match = {"matched": False, "match_type": "none", "cited_po": norm.po_number}
            msg = f"Invoice cites PO '{norm.po_number}', which does not exist in procurement records."
            ctx.add_finding("R06", "fail", "PO_NOT_FOUND", msg, ctx.po_match)
            return StageResult("failed", f"Cited PO {norm.po_number} not found", details=ctx.po_match)

        ctx.po_match = {
            "matched": True,
            "match_type": "explicit",
            "po_id": found.id,
            "po_number": found.po_number,
            "po_vendor_id": found.vendor_id,
            "po_status": found.status,
            "po_currency": found.currency,
            "po_amount": found.amount,
            "description": found.description,
        }
        return StageResult(
            "passed",
            f"Identified {found.po_number} via explicit reference on invoice",
            details={
                "match_type": "explicit",
                "po_number": found.po_number,
                "po_amount": str(found.amount),
                "description": found.description,
            },
        )

    # 2. Implied PO lookup: open / partially_invoiced POs for this vendor
    open_pos = (
        db.query(PurchaseOrder)
        .filter(
            PurchaseOrder.vendor_id == vendor_id,
            PurchaseOrder.status.in_(["open", "partially_invoiced"]),
        )
        .all()
    )

    if not open_pos:
        ctx.po_match = {"matched": False, "match_type": "none"}
        msg = f"No PO cited on invoice and no open POs found for {vendor_name}."
        ctx.add_finding("R06", "fail", "PO_NOT_FOUND", msg)
        return StageResult("failed", f"No open PO found for {vendor_name}")

    # Filter to POs whose remaining balance can plausibly absorb this invoice (within tolerance)
    inv_total = norm.total or Decimal("0.00")
    candidates = []
    for po in open_pos:
        invoiced, remaining = compute_po_balances(db, po)
        tol_pct = Decimal(str(po.tolerance_pct)) if po.tolerance_pct is not None else TOLERANCE_PCT
        tol_abs = Decimal(str(po.tolerance_abs)) if po.tolerance_abs is not None else TOLERANCE_ABS
        max_allowed = remaining + min((remaining * tol_pct / Decimal("100")).quantize(CENT), tol_abs)
        if inv_total <= max_allowed or len(open_pos) == 1:
            candidates.append((po, invoiced, remaining))

    if len(candidates) == 1:
        po, _invoiced, remaining = candidates[0]
        ctx.po_match = {
            "matched": True,
            "match_type": "inferred",
            "po_id": po.id,
            "po_number": po.po_number,
            "po_vendor_id": po.vendor_id,
            "po_status": po.status,
            "po_currency": po.currency,
            "po_amount": po.amount,
            "description": po.description,
        }
        ctx.add_finding(
            "W06", "warning", "PO_INFERRED",
            f"No PO number cited on invoice; inferred {po.po_number} "
            f"(only open PO for {vendor_name}, remaining balance {money_str(remaining)})."
        )
        return StageResult(
            "warning",
            f"No PO cited — inferred {po.po_number} (sole open PO for {vendor_name})",
            details={
                "match_type": "inferred",
                "po_number": po.po_number,
                "po_amount": str(po.amount),
                "remaining_before": str(remaining),
            },
        )

    if len(candidates) > 1:
        po_list = [p.po_number for p, _, _ in candidates]
        ctx.po_match = {"matched": False, "match_type": "ambiguous", "candidates": po_list}
        msg = f"No PO cited and {len(candidates)} open POs ({', '.join(po_list)}) could match. Reviewer must select one."
        ctx.add_finding("R07", "fail", "PO_AMBIGUOUS", msg, {"candidates": po_list})
        return StageResult("failed", f"Ambiguous PO match ({len(candidates)} candidates)", details={"candidates": po_list})

    ctx.po_match = {"matched": False, "match_type": "none"}
    msg = f"No PO cited and none of {vendor_name}'s open POs has sufficient remaining balance for {money_str(inv_total)}."
    ctx.add_finding("R06", "fail", "PO_NOT_FOUND", msg)
    return StageResult("failed", "No open PO covers invoice amount")


# ---------------------------------------------------------------------------
# Stage 9: PO Matching & Tolerance Validation
# ---------------------------------------------------------------------------
def stage_po_match(ctx: PipelineContext, db) -> StageResult:
    if not ctx.po_match or not ctx.po_match.get("matched"):
        return StageResult("skipped", "Skipped — no PO identified")

    po = db.query(PurchaseOrder).filter(PurchaseOrder.id == ctx.po_match["po_id"]).first()
    inv = ctx.normalized
    vendor_id = ctx.vendor_match["vendor_id"]

    if po.vendor_id != vendor_id:
        msg = f"PO {po.po_number} belongs to a different vendor than '{ctx.vendor_match['vendor_name']}'."
        ctx.add_finding("R06", "fail", "PO_VENDOR_MISMATCH", msg)
        return StageResult("failed", "PO vendor mismatch")

    if po.status in ("closed", "fully_invoiced"):
        msg = f"PO {po.po_number} is already '{po.status}' and cannot accept further invoices."
        ctx.add_finding("R08", "fail", "PO_CLOSED", msg)
        return StageResult("failed", f"PO {po.po_number} is {po.status}")

    invoiced_before, remaining_before = compute_po_balances(db, po)
    linked_invoices = (
        db.query(Invoice)
        .filter(
            Invoice.po_id == po.id,
            Invoice.is_archived == False,  # noqa: E712
            Invoice.status.in_(["auto_approved", "approved"]),
        )
        .all()
    )
    prior_numbers = [i.invoice_number for i in linked_invoices if i.invoice_number]

    inv_total = inv.total or Decimal("0.00")
    tol_pct = Decimal(str(po.tolerance_pct)) if po.tolerance_pct is not None else TOLERANCE_PCT
    tol_abs = Decimal(str(po.tolerance_abs)) if po.tolerance_abs is not None else TOLERANCE_ABS

    # Variance is measured against the *remaining* balance so split invoices are tracked accurately.
    overage = (inv_total - remaining_before).quantize(CENT)
    allowed_overage = min((remaining_before * tol_pct / Decimal("100")).quantize(CENT), tol_abs)
    variance_pct = float((overage / remaining_before * Decimal("100")).quantize(CENT)) if remaining_before > 0 else 100.0
    within_tolerance = overage <= allowed_overage

    ctx.po_match.update({
        "po_amount": po.amount,
        "invoiced_before": invoiced_before,
        "remaining_before": remaining_before,
        "invoice_amount": inv_total,
        "overage": overage,
        "variance_pct": variance_pct,
        "tolerance_pct": float(tol_pct),
        "tolerance_abs": float(tol_abs),
        "allowed_overage": allowed_overage,
        "within_tolerance": within_tolerance,
        "prior_invoices": prior_numbers,
        "utilisation_before_pct": round(float(invoiced_before / po.amount * 100), 1) if po.amount > 0 else 0.0,
        "utilisation_after_pct": round(float((invoiced_before + inv_total) / po.amount * 100), 1) if po.amount > 0 else 0.0,
    })

    details = {
        "po_number": po.po_number,
        "match_type": ctx.po_match["match_type"],
        "po_amount": str(po.amount),
        "invoiced_before": str(invoiced_before),
        "remaining_before": str(remaining_before),
        "invoice_amount": str(inv_total),
        "variance_pct": variance_pct,
        "tolerance_pct": float(tol_pct),
        "allowed_overage": str(allowed_overage),
        "prior_invoices": prior_numbers,
        "within_tolerance": within_tolerance,
    }

    if not within_tolerance:
        prior_note = (
            f" {po.po_number} already has {money_str(invoiced_before)} invoiced ({', '.join(prior_numbers)})."
            if prior_numbers
            else ""
        )
        msg = (
            f"Invoice {money_str(inv_total)} exceeds remaining PO balance {money_str(remaining_before)} "
            f"by {money_str(overage)} ({variance_pct:+.1f}%, tolerance {float(tol_pct):.1f}% capped at {money_str(tol_abs)})."
            f"{prior_note}"
        )
        ctx.add_finding("R08", "fail", "OVER_TOLERANCE", msg, details)
        return StageResult(
            "failed",
            f"Over remaining PO balance by {money_str(overage)} ({variance_pct:+.1f}% > {float(tol_pct):.1f}%)",
            details=details,
        )

    if overage > Decimal("0.00"):
        ctx.add_finding(
            "W07", "warning", "WITHIN_TOLERANCE_VARIANCE",
            f"Invoice exceeds remaining PO balance by {money_str(overage)} ({variance_pct:+.2f}%), within {float(tol_pct):.1f}% tolerance."
        )
        return StageResult(
            "warning",
            f"Matched {po.po_number} — +{variance_pct:.2f}% variance (within ±{float(tol_pct):.1f}% tolerance)",
            details=details,
        )

    return StageResult(
        "passed",
        f"Matched {po.po_number} — {money_str(inv_total)} fits within remaining balance {money_str(remaining_before)}",
        details=details,
    )


# ---------------------------------------------------------------------------
# Stage 10: Risk & Exception Analysis
# ---------------------------------------------------------------------------
def stage_risk(ctx: PipelineContext, _db) -> StageResult:
    flags: List[str] = []
    score = 0

    for f in ctx.findings:
        if f.severity == "fail":
            flags.append(f"{f.rule_id}: {f.code}")
            score += 40
        elif f.severity == "warning":
            flags.append(f"{f.rule_id}: {f.code}")
            score += 10

    ctx.risk_flags = flags
    ctx.risk_score = min(score, 100)

    if score >= 40:
        return StageResult(
            "warning",
            f"Risk score {ctx.risk_score}/100 — {len(flags)} exception flag(s) raised",
            details={"risk_score": ctx.risk_score, "flags": flags},
        )
    if flags:
        return StageResult(
            "warning",
            f"Low risk ({ctx.risk_score}/100) — {len(flags)} informational note(s)",
            details={"risk_score": ctx.risk_score, "flags": flags},
        )
    return StageResult(
        "passed",
        "Clean run — risk score 0/100, no exception flags",
        details={"risk_score": 0, "flags": []},
    )


# ---------------------------------------------------------------------------
# Stage 11: Deterministic Decision Engine
# ---------------------------------------------------------------------------
def stage_decision(ctx: PipelineContext, _db) -> StageResult:
    decision, headline, explanation, fired = evaluate_decision(ctx)
    ctx.decision = decision
    ctx.headline = headline
    ctx.explanation = explanation
    ctx.fired_rules = fired

    status = "passed" if decision == "AUTO_APPROVED" else ("warning" if decision == "NEEDS_REVIEW" else "failed")
    return StageResult(
        status,
        headline,
        details={
            "decision": decision,
            "headline": headline,
            "explanation": explanation,
            "fired_rules": fired,
        },
    )
