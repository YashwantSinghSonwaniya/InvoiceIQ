"""Gemini REST API structured invoice extractor (text + vision).

Uses httpx directly against the Gemini generateContent endpoint with
responseMimeType='application/json' and a strict JSON schema so no extra SDK
dependency is required. Results are cached in SQLite by file SHA-256.
"""
from __future__ import annotations

import base64
import json
import logging
from typing import List, Optional, Tuple

import httpx

from app.config import GEMINI_API_KEY, LLM_ENABLED, LLM_MODEL, LLM_TIMEOUT_SECONDS
from app.extractors.schema import ExtractedInvoice
from app.models import ExtractionCache

log = logging.getLogger(__name__)

SYSTEM_PROMPT = (
    "You are an accounts-payable document extraction engine. Extract ONLY values "
    "that explicitly appear on the invoice. NEVER invent, guess, or calculate missing "
    "values — return null if a field is absent. For every populated field, include a "
    "short verbatim quote in `evidence`. Return valid JSON matching the schema."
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
                "total": {"type": "STRING", "nullable": True},
            },
        },
    },
    "required": ["currency", "tax_inclusive", "line_items"],
}


def is_llm_configured() -> bool:
    return bool(LLM_ENABLED and GEMINI_API_KEY)


def extract_with_llm(
    raw_text: str,
    page_images_png: Optional[List[bytes]] = None,
    file_sha256: Optional[str] = None,
    db=None,
) -> Tuple[Optional[ExtractedInvoice], Optional[str]]:
    """Return (ExtractedInvoice, error_message). Never raises."""
    if not is_llm_configured():
        return None, "LLM not configured (GEMINI_API_KEY unset)"

    cache_method = f"gemini:{LLM_MODEL}"
    if db is not None and file_sha256:
        cached = (
            db.query(ExtractionCache)
            .filter_by(file_sha256=file_sha256, method=cache_method)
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

    url = f"https://generativelanguage.googleapis.com/v1beta/models/{LLM_MODEL}:generateContent"
    payload = {
        "systemInstruction": {"parts": [{"text": SYSTEM_PROMPT}]},
        "contents": [{"role": "user", "parts": parts}],
        "generationConfig": {
            "temperature": 0.0,
            "responseMimeType": "application/json",
            "responseSchema": RESPONSE_SCHEMA,
        },
    }

    last_err = None
    for attempt in range(2):
        try:
            with httpx.Client(timeout=LLM_TIMEOUT_SECONDS) as client:
                resp = client.post(url, params={"key": GEMINI_API_KEY}, json=payload)
            if resp.status_code != 200:
                last_err = f"Gemini HTTP {resp.status_code}: {resp.text[:200]}"
                continue
            body = resp.json()
            text_out = body["candidates"][0]["content"]["parts"][0]["text"]
            parsed = json.loads(text_out)
            # Clean null values in evidence dict
            if isinstance(parsed.get("evidence"), dict):
                parsed["evidence"] = {k: v for k, v in parsed["evidence"].items() if v}
            extracted = ExtractedInvoice.model_validate(parsed)

            if db is not None and file_sha256:
                try:
                    db.merge(ExtractionCache(
                        file_sha256=file_sha256,
                        method=cache_method,
                        payload=extracted.model_dump(),
                    ))
                    db.commit()
                except Exception:
                    db.rollback()
            return extracted, None
        except Exception as exc:
            last_err = f"{type(exc).__name__}: {exc}"
            log.warning("LLM extraction attempt %d failed: %s", attempt + 1, last_err)

    return None, last_err or "LLM extraction failed"
