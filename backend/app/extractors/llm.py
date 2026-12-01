"""Gemini REST API structured invoice extractor (text + vision).

Uses httpx directly against the Gemini generateContent endpoint with the
`x-goog-api-key` header (never in query strings), `responseMimeType='application/json'`,
and a strict JSON schema. Supports automatic model fallback on transient 503/429
spikes and caches results in the DB by file SHA-256.
"""
from __future__ import annotations

import base64
import json
import logging
from typing import List, Optional, Tuple

import httpx

from app.config import (
    GEMINI_API_KEY,
    LLM_ENABLED,
    LLM_FALLBACK_MODELS,
    LLM_MODEL,
    LLM_TIMEOUT_SECONDS,
)
from app.extractors.schema import ExtractedInvoice
from app.models import ExtractionCache

log = logging.getLogger(__name__)

SYSTEM_PROMPT = (
    "You are an accounts-payable document extraction engine. Extract ONLY values "
    "that explicitly appear on the invoice. NEVER invent, guess, or calculate missing "
    "values — return null if a field is absent. Keep `subtotal` (pre-discount), "
    "`discount` (positive number), and `taxable_amount` distinct when shown. "
    "Extract all line items accurately. For populated fields, include a short verbatim "
    "quote in `evidence`. Return valid JSON matching the schema."
)

RESPONSE_SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "vendor_name": {"type": "STRING", "nullable": True},
        "vendor_gstin": {"type": "STRING", "nullable": True},
        "invoice_number": {"type": "STRING", "nullable": True},
        "invoice_date": {"type": "STRING", "nullable": True},
        "due_date": {"type": "STRING", "nullable": True},
        "po_number": {"type": "STRING", "nullable": True},
        "currency": {"type": "STRING"},
        "subtotal": {"type": "NUMBER", "nullable": True},
        "discount": {"type": "NUMBER", "nullable": True},
        "taxable_amount": {"type": "NUMBER", "nullable": True},
        "cgst": {"type": "NUMBER", "nullable": True},
        "sgst": {"type": "NUMBER", "nullable": True},
        "igst": {"type": "NUMBER", "nullable": True},
        "tax_total": {"type": "NUMBER", "nullable": True},
        "round_off": {"type": "NUMBER", "nullable": True},
        "total": {"type": "NUMBER", "nullable": True},
        "tax_inclusive": {"type": "BOOLEAN"},
        "line_items": {
            "type": "ARRAY",
            "items": {
                "type": "OBJECT",
                "properties": {
                    "line_no": {"type": "INTEGER"},
                    "description": {"type": "STRING"},
                    "quantity": {"type": "NUMBER", "nullable": True},
                    "unit_price": {"type": "NUMBER", "nullable": True},
                    "amount": {"type": "NUMBER", "nullable": True},
                },
                "required": ["description"],
            },
        },
        "evidence": {
            "type": "OBJECT",
            "properties": {
                "vendor_name": {"type": "STRING", "nullable": True},
                "invoice_number": {"type": "STRING", "nullable": True},
                "po_number": {"type": "STRING", "nullable": True},
                "discount": {"type": "STRING", "nullable": True},
                "total": {"type": "STRING", "nullable": True},
            },
        },
    },
    "required": ["currency", "tax_inclusive", "line_items"],
}


def is_llm_configured() -> bool:
    return bool(LLM_ENABLED and GEMINI_API_KEY)


def _candidate_models() -> List[str]:
    seen = []
    for m in [LLM_MODEL, *LLM_FALLBACK_MODELS]:
        if m and m not in seen:
            seen.append(m)
    return seen


def _sanitize_error(resp: httpx.Response) -> str:
    """Return a short, secret-free error summary from a Gemini HTTP response."""
    try:
        err = resp.json().get("error", {})
        status = err.get("status") or resp.status_code
        msg = (err.get("message") or "").strip().splitlines()[0][:140]
        return f"Gemini HTTP {resp.status_code} ({status}): {msg}"
    except Exception:
        return f"Gemini HTTP {resp.status_code}"


def extract_with_llm(
    raw_text: str,
    page_images_png: Optional[List[bytes]] = None,
    file_sha256: Optional[str] = None,
    db=None,
) -> Tuple[Optional[ExtractedInvoice], Optional[str]]:
    """Return (ExtractedInvoice, error_message). Never raises or logs secrets."""
    if not is_llm_configured():
        return None, "LLM not configured (GEMINI_API_KEY unset)"

    models = _candidate_models()

    # Check cache across any configured Gemini model for this file hash
    if db is not None and file_sha256:
        for m in models:
            cached = (
                db.query(ExtractionCache)
                .filter_by(file_sha256=file_sha256, method=f"gemini:{m}")
                .first()
            )
            if cached and cached.payload:
                try:
                    return ExtractedInvoice.model_validate(cached.payload), None
                except Exception:
                    pass

    parts = []
    if page_images_png:
        parts.append({"text": "Extract invoice fields from these scanned invoice page image(s)."})
        for img_bytes in page_images_png[:3]:
            parts.append({
                "inlineData": {
                    "mimeType": "image/png",
                    "data": base64.b64encode(img_bytes).decode("ascii"),
                }
            })
    if raw_text and raw_text.strip():
        parts.append({"text": f"Invoice text:\n\n{raw_text[:15000]}"})

    if not parts:
        return None, "No text or page images available for LLM extraction"

    payload = {
        "systemInstruction": {"parts": [{"text": SYSTEM_PROMPT}]},
        "contents": [{"role": "user", "parts": parts}],
        "generationConfig": {
            "temperature": 0.0,
            "responseMimeType": "application/json",
            "responseSchema": RESPONSE_SCHEMA,
        },
    }
    headers = {"x-goog-api-key": GEMINI_API_KEY}

    last_err = None
    for model in models:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
        try:
            with httpx.Client(timeout=LLM_TIMEOUT_SECONDS) as client:
                resp = client.post(url, headers=headers, json=payload)
            if resp.status_code != 200:
                last_err = _sanitize_error(resp)
                log.warning("Gemini model=%s failed: %s", model, last_err)
                # Auth errors won't be fixed by trying another model
                if resp.status_code in (400, 401, 403):
                    break
                continue

            body = resp.json()
            text_out = body["candidates"][0]["content"]["parts"][0]["text"]
            parsed = json.loads(text_out)
            if isinstance(parsed.get("evidence"), dict):
                parsed["evidence"] = {k: v for k, v in parsed["evidence"].items() if v}
            if parsed.get("discount") is not None:
                parsed["discount"] = abs(float(parsed["discount"]))
            extracted = ExtractedInvoice.model_validate(parsed)
            log.info("Gemini extraction succeeded with model=%s", model)

            if db is not None and file_sha256:
                try:
                    db.merge(ExtractionCache(
                        file_sha256=file_sha256,
                        method=f"gemini:{model}",
                        payload=extracted.model_dump(),
                    ))
                    db.commit()
                except Exception:
                    db.rollback()
            return extracted, None
        except Exception as exc:
            last_err = f"{type(exc).__name__} on {model}"
            log.warning("Gemini model=%s error: %s", model, last_err)

    return None, last_err or "LLM extraction failed"
