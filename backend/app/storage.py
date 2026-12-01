"""Dual-backend PDF storage abstraction: private Cloudflare R2 (S3-compatible via boto3)
with automatic local filesystem fallback.

- Content-addressed keys: `<R2_PREFIX>/<sha256>.pdf`, stored in `ProcessingRun.file_path`
  as `r2://<R2_PREFIX>/<sha256>.pdf` so existing local file_path rows remain 100% compatible.
- Streams R2 downloads in chunks so large PDFs are never buffered entirely in memory.
- Distinguishes genuinely missing objects (`StorageNotFoundError` -> HTTP 404) from
  transient R2 connectivity/service outages (`StorageUnavailableError` -> HTTP 503).
- Never logs or exposes R2 credentials, account IDs, or bucket URLs.
"""
from __future__ import annotations

import logging
from functools import lru_cache
from pathlib import Path
from typing import Iterator, Optional, Tuple

from app.config import (
    R2_ACCESS_KEY_ID,
    R2_ACCOUNT_ID,
    R2_BUCKET,
    R2_ENABLED,
    R2_PREFIX,
    R2_SECRET_ACCESS_KEY,
    UPLOAD_DIR,
)

log = logging.getLogger(__name__)

R2_SCHEME = "r2://"
STREAM_CHUNK_BYTES = 64 * 1024  # 64 KB chunks


class StorageError(Exception):
    """Base storage error."""


class StorageNotFoundError(StorageError):
    """Raised when an object genuinely does not exist in storage (HTTP 404)."""


class StorageUnavailableError(StorageError):
    """Raised on transient R2 connectivity, timeout, or 5xx errors (HTTP 503)."""


def is_r2_configured() -> bool:
    return bool(R2_ENABLED)


def is_r2_ref(ref: Optional[str]) -> bool:
    return bool(ref and ref.startswith(R2_SCHEME))


def r2_key_for_sha256(sha256: str) -> str:
    prefix = R2_PREFIX.strip("/")
    return f"{prefix}/{sha256}.pdf" if prefix else f"{sha256}.pdf"


def parse_r2_key(ref: str) -> str:
    if not is_r2_ref(ref):
        raise ValueError("Not an r2:// reference")
    return ref[len(R2_SCHEME) :].lstrip("/")


def _is_not_found_client_error(exc: Exception) -> bool:
    resp = getattr(exc, "response", None) or {}
    code = str(resp.get("Error", {}).get("Code", ""))
    status = resp.get("ResponseMetadata", {}).get("HTTPStatusCode")
    return status == 404 or code in {"404", "NoSuchKey", "NotFound"}


@lru_cache(maxsize=1)
def _get_r2_client():
    import boto3
    from botocore.config import Config as BotoConfig

    endpoint = f"https://{R2_ACCOUNT_ID}.r2.cloudflarestorage.com"
    cfg = BotoConfig(
        connect_timeout=5,
        read_timeout=15,
        retries={"max_attempts": 3, "mode": "standard"},
        signature_version="s3v4",
    )
    return boto3.client(
        "s3",
        endpoint_url=endpoint,
        aws_access_key_id=R2_ACCESS_KEY_ID,
        aws_secret_access_key=R2_SECRET_ACCESS_KEY,
        region_name="auto",
        config=cfg,
    )


def put_pdf(sha256: str, data: bytes, local_path: Optional[Path] = None) -> Tuple[str, str, Optional[str]]:
    """Persist PDF bytes to Cloudflare R2 if configured, else local filesystem.

    Returns (storage_ref, backend_used, sanitized_warning):
      - backend_used is 'r2' or 'local'
      - On R2 connectivity/service failure, gracefully falls back to local_path (or UPLOAD_DIR)
        and returns a sanitized warning string (never containing credentials).
    """
    fallback_path = local_path or (UPLOAD_DIR / f"{sha256}.pdf")
    if not fallback_path.exists():
        fallback_path.write_bytes(data)

    if not is_r2_configured():
        return str(fallback_path), "local", None

    key = r2_key_for_sha256(sha256)
    ref = f"{R2_SCHEME}{key}"
    try:
        client = _get_r2_client()
        # Idempotent check: skip re-upload if this exact SHA-256 object already exists
        already_present = False
        try:
            client.head_object(Bucket=R2_BUCKET, Key=key)
            already_present = True
        except Exception as head_exc:
            if not _is_not_found_client_error(head_exc):
                raise

        if not already_present:
            client.put_object(
                Bucket=R2_BUCKET,
                Key=key,
                Body=data,
                ContentType="application/pdf",
            )
        return ref, "r2", None
    except Exception as exc:
        err_name = type(exc).__name__
        log.warning("R2 upload failed (%s); falling back to local storage", err_name)
        return str(fallback_path), "local", f"R2 unavailable ({err_name}); stored locally"


def _close_body(body) -> None:
    try:
        body.close()
    except Exception:
        pass


def open_r2_stream(ref: str) -> Tuple[Iterator[bytes], Optional[int]]:
    """Open a streaming iterator over an R2 PDF object.

    Eagerly reads only the first 64 KB chunk before returning so initial read/timeout
    failures are converted into `StorageUnavailableError` (HTTP 503) before response
    headers are sent, while keeping the rest of the PDF streamed chunk by chunk.

    Raises:
      - StorageNotFoundError when the object does not exist (404 / NoSuchKey).
      - StorageUnavailableError on connectivity, timeout, auth, or 5xx failures (503).
    """
    if not is_r2_configured():
        raise StorageUnavailableError("Cloudflare R2 storage is not configured on this server.")

    key = parse_r2_key(ref)
    try:
        client = _get_r2_client()
        resp = client.get_object(Bucket=R2_BUCKET, Key=key)
    except Exception as exc:
        if _is_not_found_client_error(exc):
            raise StorageNotFoundError("PDF object not found in object storage.") from exc
        log.warning("R2 fetch failed (%s)", type(exc).__name__)
        raise StorageUnavailableError("Temporary object storage error while retrieving PDF.") from exc

    body = resp["Body"]
    content_length = resp.get("ContentLength")

    def _raw_iter() -> Iterator[bytes]:
        if hasattr(body, "iter_chunks"):
            for chunk in body.iter_chunks(chunk_size=STREAM_CHUNK_BYTES):
                if chunk:
                    yield chunk
        else:
            while True:
                chunk = body.read(STREAM_CHUNK_BYTES)
                if not chunk:
                    break
                yield chunk

    raw_stream = _raw_iter()
    try:
        first_chunk = next(raw_stream, None)
    except Exception as exc:
        _close_body(body)
        if _is_not_found_client_error(exc):
            raise StorageNotFoundError("PDF object not found in object storage.") from exc
        log.warning("R2 stream initial read failed (%s)", type(exc).__name__)
        raise StorageUnavailableError("Temporary object storage error while retrieving PDF.") from exc

    def _chunk_iter() -> Iterator[bytes]:
        try:
            if first_chunk:
                yield first_chunk
            for chunk in raw_stream:
                yield chunk
        except StorageError:
            raise
        except Exception as exc:
            log.warning("R2 stream read failed (%s)", type(exc).__name__)
            raise StorageUnavailableError("Temporary object storage error while streaming PDF.") from exc
        finally:
            _close_body(body)

    return _chunk_iter(), content_length
