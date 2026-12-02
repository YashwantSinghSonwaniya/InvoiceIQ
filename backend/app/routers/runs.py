"""Processing runs, sample launcher, PDF preview, and real-time SSE streaming."""
from __future__ import annotations

import asyncio
import json
import re
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, File, Header, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse, StreamingResponse
from sqlalchemy.orm import Session

from app.config import INCOMING_DIR, MAX_UPLOAD_BYTES, SAMPLES_DIR, UPLOAD_DIR
from app.database import SessionLocal, get_db
from app.models import AuditEvent, Invoice, ProcessingRun, RunStep
from app.pipeline.orchestrator import create_run, launch_run_async
from app.storage import (
    StorageNotFoundError,
    StorageUnavailableError,
    is_legacy_r2_ref,
    is_remote_ref,
    is_tigris_configured,
    is_tigris_ref,
    open_tigris_stream,
)

router = APIRouter(prefix="/api", tags=["runs"])


def _load_manifest() -> List[Dict[str, Any]]:
    manifest_path = SAMPLES_DIR / "manifest.json"
    if not manifest_path.exists():
        return []
    return json.loads(manifest_path.read_text(encoding="utf-8"))


def _serialize_step(s: RunStep) -> Dict[str, Any]:
    return {
        "id": s.id,
        "seq": s.seq,
        "stage_key": s.stage_key,
        "label": s.label,
        "status": s.status,
        "summary": s.summary or "",
        "details": s.details or {},
        "started_at": s.started_at.isoformat() if s.started_at else None,
        "duration_ms": s.duration_ms,
    }


def _resolve_local_or_sample_pdf(run: ProcessingRun) -> Optional[Path]:
    """Return a local disk PDF path if available:
    1. Legacy/local `run.file_path` (when not a remote tigris:// or r2:// ref)
    2. Cross-host local content-addressed copy `UPLOAD_DIR/<sha256>.pdf`
    3. Bundled sample PDF in `SAMPLES_DIR` for sample runs
    """
    if run.file_path and not is_remote_ref(run.file_path):
        p = Path(run.file_path)
        if p.is_file():
            return p
    if run.file_sha256:
        by_hash = UPLOAD_DIR / f"{run.file_sha256}.pdf"
        if by_hash.is_file():
            return by_hash
    if run.source == "sample" and run.sample_id:
        entry = next((m for m in _load_manifest() if m.get("id") == run.sample_id), None)
        if entry and entry.get("file"):
            sample_path = SAMPLES_DIR / entry["file"]
            if sample_path.is_file():
                return sample_path
    return None


def _run_has_file(run: ProcessingRun) -> bool:
    if is_tigris_ref(run.file_path) and is_tigris_configured():
        return True
    return _resolve_local_or_sample_pdf(run) is not None


def _serialize_invoice_brief(
    inv: Invoice,
    filename_original: Optional[str] = None,
) -> Dict[str, Any]:
    return {
        "id": inv.id,
        "run_id": inv.run_id,
        "filename_original": filename_original,
        "vendor_id": inv.vendor_id,
        "vendor_name": inv.vendor.name if inv.vendor else inv.vendor_name_raw,
        "vendor_name_raw": inv.vendor_name_raw,
        "vendor_gstin": inv.vendor_gstin,
        "invoice_number": inv.invoice_number,
        "invoice_date": inv.invoice_date.isoformat() if inv.invoice_date else None,
        "due_date": inv.due_date.isoformat() if inv.due_date else None,
        "currency": inv.currency,
        "subtotal": float(inv.subtotal) if inv.subtotal is not None else None,
        "discount": float(inv.discount) if inv.discount is not None else None,
        "taxable_amount": (
            round(float(inv.subtotal) - float(inv.discount or 0), 2)
            if inv.subtotal is not None
            else None
        ),
        "tax_total": float(inv.tax_total) if inv.tax_total is not None else None,
        "cgst": float(inv.cgst) if inv.cgst is not None else None,
        "sgst": float(inv.sgst) if inv.sgst is not None else None,
        "igst": float(inv.igst) if inv.igst is not None else None,
        "round_off": float(inv.round_off) if inv.round_off is not None else None,
        "total": float(inv.total) if inv.total is not None else None,
        "tax_inclusive": bool(inv.tax_inclusive),
        "po_number_raw": inv.po_number_raw,
        "po_id": inv.po_id,
        "po_number": inv.purchase_order.po_number if inv.purchase_order else None,
        "po_match_type": inv.po_match_type,
        "source_type": inv.source_type,
        "extraction_method": inv.extraction_method,
        "decision": inv.decision,
        "status": inv.status,
        "is_duplicate": bool(inv.is_duplicate),
        "duplicate_of_id": inv.duplicate_of_id,
        "reviewed_by": inv.reviewed_by,
        "review_comment": inv.review_comment,
        "reviewed_at": inv.reviewed_at.isoformat() if inv.reviewed_at else None,
        "created_at": inv.created_at.isoformat() if inv.created_at else None,
        "lines": [
            {
                "line_no": li.line_no,
                "description": li.description,
                "quantity": float(li.quantity) if li.quantity is not None else None,
                "unit_price": float(li.unit_price) if li.unit_price is not None else None,
                "amount": float(li.amount) if li.amount is not None else None,
            }
            for li in (inv.lines or [])
        ],
    }


def _serialize_run(
    run: ProcessingRun,
    db: Session,
    include_steps: bool = False,
    invoice_status_map: Optional[Dict[int, str]] = None,
) -> Dict[str, Any]:
    inv_status: Optional[str] = None
    inv: Optional[Invoice] = None
    if run.invoice_id:
        if invoice_status_map is not None:
            inv_status = invoice_status_map.get(run.invoice_id)
        else:
            inv = db.query(Invoice).filter(Invoice.id == run.invoice_id).first()
            inv_status = inv.status if inv else None

    out: Dict[str, Any] = {
        "id": run.id,
        "filename_original": run.filename_original,
        "source": run.source,
        "sample_id": run.sample_id,
        "status": run.status,
        "decision": run.decision,  # original automated system decision (preserved)
        "invoice_status": inv_status,
        "final_status": inv_status or run.decision or run.status,
        "headline": run.headline,
        "explanation": run.explanation,
        "reasons": run.reasons or [],
        "invoice_id": run.invoice_id,
        "has_file": _run_has_file(run),
        "created_at": run.created_at.isoformat() if run.created_at else None,
        "started_at": run.started_at.isoformat() if run.started_at else None,
        "finished_at": run.finished_at.isoformat() if run.finished_at else None,
        "duration_ms": run.duration_ms,
    }
    if include_steps:
        steps = (
            db.query(RunStep)
            .filter(RunStep.run_id == run.id)
            .order_by(RunStep.seq.asc())
            .all()
        )
        out["steps"] = [_serialize_step(s) for s in steps]

        if inv is None and run.invoice_id:
            inv = db.query(Invoice).filter(Invoice.id == run.invoice_id).first()
        out["invoice"] = (
            _serialize_invoice_brief(inv, filename_original=run.filename_original)
            if inv
            else None
        )

        events = (
            db.query(AuditEvent)
            .filter(AuditEvent.run_id == run.id)
            .order_by(AuditEvent.id.asc())
            .all()
        )
        out["audit_events"] = [
            {
                "id": e.id,
                "actor": e.actor,
                "action": e.action,
                "from_status": e.from_status,
                "to_status": e.to_status,
                "details": e.details or {},
                "created_at": e.created_at.isoformat() if e.created_at else None,
            }
            for e in events
        ]
    return out


@router.get("/samples")
def list_samples():
    return _load_manifest()


def _sanitize_filename(name: Optional[str]) -> str:
    base = Path(name or "invoice.pdf").name
    cleaned = re.sub(r"[^A-Za-z0-9._\- ()]", "_", base).strip()
    return (cleaned or "invoice.pdf")[:180]


@router.post("/runs", status_code=202)
async def upload_and_run(file: UploadFile = File(...), db: Session = Depends(get_db)):
    raw_name = _sanitize_filename(file.filename)
    content = await file.read()
    if len(content) > MAX_UPLOAD_BYTES + 1024:
        # Let intake stage still record an orderly rejection for oversized files,
        # but guard memory against absurdly large payloads (> MAX + 10 MB).
        if len(content) > MAX_UPLOAD_BYTES * 2:
            raise HTTPException(status_code=413, detail="File too large")

    tmp_path = INCOMING_DIR / f"{uuid.uuid4().hex}.upload"
    tmp_path.write_bytes(content)

    run = create_run(db, filename_original=raw_name, source="upload")
    launch_run_async(run.id, tmp_path, raw_name)
    return {"run_id": run.id, "status": run.status}


@router.post("/runs/sample/{sample_id}", status_code=202)
def run_sample(sample_id: str, db: Session = Depends(get_db)):
    manifest = _load_manifest()
    entry = next((m for m in manifest if m["id"] == sample_id), None)
    if not entry:
        raise HTTPException(status_code=404, detail=f"Sample '{sample_id}' not found")

    src_pdf = SAMPLES_DIR / entry["file"]
    if not src_pdf.exists():
        raise HTTPException(status_code=404, detail="Sample PDF missing on disk")

    fname = entry.get("upload_as", entry["file"])
    tmp_path = INCOMING_DIR / f"{uuid.uuid4().hex}.pdf"
    tmp_path.write_bytes(src_pdf.read_bytes())

    run = create_run(db, filename_original=fname, source="sample", sample_id=sample_id)
    launch_run_async(run.id, tmp_path, fname)
    return {"run_id": run.id, "status": run.status}


@router.get("/runs")
def list_runs(
    decision: Optional[str] = Query(default=None),
    status: Optional[str] = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    db: Session = Depends(get_db),
):
    q = db.query(ProcessingRun)
    if decision:
        q = q.filter(ProcessingRun.decision == decision)
    if status:
        q = q.filter(ProcessingRun.status == status)
    runs = q.order_by(ProcessingRun.created_at.desc()).limit(limit).all()
    inv_ids = [r.invoice_id for r in runs if r.invoice_id is not None]
    inv_status_map: Dict[int, str] = {}
    if inv_ids:
        for inv_id, inv_st in db.query(Invoice.id, Invoice.status).filter(Invoice.id.in_(inv_ids)).all():
            inv_status_map[inv_id] = inv_st
    return [_serialize_run(r, db, include_steps=False, invoice_status_map=inv_status_map) for r in runs]


@router.get("/runs/{run_id}")
def get_run(run_id: str, db: Session = Depends(get_db)):
    run = db.query(ProcessingRun).filter(ProcessingRun.id == run_id).first()
    if not run:
        raise HTTPException(status_code=404, detail="Run not found")
    return _serialize_run(run, db, include_steps=True)


@router.get("/runs/{run_id}/file")
def get_run_file(run_id: str, db: Session = Depends(get_db)):
    run = db.query(ProcessingRun).filter(ProcessingRun.id == run_id).first()
    if not run:
        raise HTTPException(status_code=404, detail="PDF file not available for this run")

    safe_name = _sanitize_filename(run.filename_original)

    # 1. Stream directly from private Tigris Object Storage when stored as tigris://
    if is_tigris_ref(run.file_path):
        try:
            stream, content_length = open_tigris_stream(run.file_path)
            headers = {"Content-Disposition": f'inline; filename="{safe_name}"'}
            if content_length is not None:
                headers["Content-Length"] = str(content_length)
            return StreamingResponse(stream, media_type="application/pdf", headers=headers)
        except StorageUnavailableError:
            fallback = _resolve_local_or_sample_pdf(run)
            if fallback is not None:
                return FileResponse(fallback, media_type="application/pdf", filename=safe_name)
            raise HTTPException(
                status_code=503,
                detail="Object storage is temporarily unavailable. Please retry shortly.",
            )
        except StorageNotFoundError:
            pass

    # 2. Legacy r2:// references: never silently query Tigris; serve local/sample copy if present,
    #    otherwise return a clear, controlled storage error.
    if is_legacy_r2_ref(run.file_path):
        fallback = _resolve_local_or_sample_pdf(run)
        if fallback is not None:
            return FileResponse(fallback, media_type="application/pdf", filename=safe_name)
        raise HTTPException(
            status_code=503,
            detail="This PDF references legacy Cloudflare R2 storage, which is no longer configured.",
        )

    # 3. Local filesystem (legacy file_path, UPLOAD_DIR/<sha256>.pdf, or bundled SAMPLES_DIR)
    p = _resolve_local_or_sample_pdf(run)
    if p is None:
        raise HTTPException(status_code=404, detail="PDF file not found")
    return FileResponse(p, media_type="application/pdf", filename=safe_name)


@router.get("/runs/{run_id}/events")
async def stream_run_events(
    run_id: str,
    last_event_id: Optional[str] = Header(default=None, alias="Last-Event-ID"),
):
    """Server-Sent Events endpoint that tails persisted RunStep rows from SQLite.
    Safe on reconnect and works identically for live runs and replaying completed runs.
    """
    with SessionLocal() as db:
        exists = db.query(ProcessingRun.id).filter(ProcessingRun.id == run_id).first()
        if not exists:
            raise HTTPException(status_code=404, detail="Run not found")

    async def event_generator():
        sent_state: Dict[int, str] = {}
        event_counter = int(last_event_id) if (last_event_id and last_event_id.isdigit()) else 0

        while True:
            with SessionLocal() as db:
                run = db.query(ProcessingRun).filter(ProcessingRun.id == run_id).first()
                if not run:
                    break
                steps = (
                    db.query(RunStep)
                    .filter(RunStep.run_id == run_id)
                    .order_by(RunStep.seq.asc())
                    .all()
                )
                step_payloads = [_serialize_step(s) for s in steps]
                run_status = run.status
                done_payload = (
                    {
                        "run_id": run.id,
                        "status": run.status,
                        "decision": run.decision,
                        "headline": run.headline,
                        "explanation": run.explanation,
                        "reasons": run.reasons or [],
                        "invoice_id": run.invoice_id,
                        "duration_ms": run.duration_ms,
                    }
                    if run_status in ("completed", "failed")
                    else None
                )

            for sp in step_payloads:
                sig = f"{sp['status']}|{sp['summary']}|{sp['duration_ms']}"
                if sent_state.get(sp["seq"]) != sig:
                    sent_state[sp["seq"]] = sig
                    event_counter += 1
                    yield f"id: {event_counter}\nevent: step\ndata: {json.dumps(sp)}\n\n"

            if done_payload is not None:
                event_counter += 1
                yield f"id: {event_counter}\nevent: done\ndata: {json.dumps(done_payload)}\n\n"
                break

            await asyncio.sleep(0.2)

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
