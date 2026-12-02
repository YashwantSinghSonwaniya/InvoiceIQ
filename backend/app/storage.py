"""Dual-backend PDF storage abstraction: private Tigris Object Storage
(S3-compatible via boto3) with automatic local filesystem fallback.

- Content-addressed keys: `<TIGRIS_PREFIX>/<sha256>.pdf`, stored in
  `ProcessingRun.file_path` as `tigris://<TIGRIS_PREFIX>/<sha256>.pdf`.
- Preserves compatibility with existing local `file_path` rows and explicitly
  recognizes legacy `r2://` references without reinterpreting them as Tigris objects.
- Streams downloads in 64 KB chunks with an eager first-chunk read so initial
  outages return HTTP 503 cleanly before response headers are sent.
- Never logs or exposes credentials, endpoint URLs, or bucket names in API responses.
"""
from __future__ import annotations

import logging
from functools import lru_cache
from pathlib import Path
from typing import Iterator, Optional, Tuple

from app.config import (
    TIGRIS_ACCESS_KEY_ID,
    TIGRIS_BUCKET,
    TIGRIS_ENABLED,
    TIGRIS_ENDPOINT_URL,
    TIGRIS_PREFIX,
    TIGRIS_REGION,
    TIGRIS_SECRET_ACCESS_KEY,
    UPLOAD_DIR,
)

log = logging.getLogger(__name__)

TIGRIS_SCHEME = "tigris://"
LEGACY_R2_SCHEME = "r2://"
STREAM_CHUNK_BYTES = 64 * 1024  # 64 KB chunks


class StorageError(Exception):
    """Base storage error."""


class StorageNotFoundError(StorageError):
    """Raised when an object genuinely does not exist in storage (HTTP 404)."""


class StorageUnavailableError(StorageError):
    """Raised on transient object storage connectivity, timeout, or 5xx errors (HTTP 503)."""


def is_tigris_configured() -> bool:
    return bool(TIGRIS_ENABLED)


def is_tigris_ref(ref: Optional[str]) -> bool:
    return bool(ref and ref.startswith(TIGRIS_SCHEME))


def is_legacy_r2_ref(ref: Optional[str]) -> bool:
    return bool(ref and ref.startswith(LEGACY_R2_SCHEME))


def is_remote_ref(ref: Optional[str]) -> bool:
    return is_tigris_ref(ref) or is_legacy_r2_ref(ref)


def tigris_key_for_sha256(sha256: str) -> str:
    prefix = TIGRIS_PREFIX.strip("/")
    return f"{prefix}/{sha256}.pdf" if prefix else f"{sha256}.pdf"


def parse_tigris_key(ref: str) -> str:
    if not is_tigris_ref(ref):
        raise ValueError("Not a tigris:// reference")
    return ref[len(TIGRIS_SCHEME) :].lstrip("/")


def _is_not_found_client_error(exc: Exception) -> bool:
    resp = getattr(exc, "response", None) or {}
    code = str(resp.get("Error", {}).get("Code", ""))
    status = resp.get("ResponseMetadata", {}).get("HTTPStatusCode")
    return status == 404 or code in {"404", "NoSuchKey", "NotFound"}


def _close_body(body) -> None:
    try:
        body.close()
    except Exception:
        pass


@lru_cache(maxsize=1)
def _get_tigris_client():
    import boto3
    from botocore.config import Config as BotoConfig

    cfg = BotoConfig(
        connect_timeout=5,
        read_timeout=15,
        retries={"max_attempts": 3, "mode": "standard"},
        signature_version="s3v4",
    )
    return boto3.client(
        "s3",
        endpoint_url=TIGRIS_ENDPOINT_URL,
        aws_access_key_id=TIGRIS_ACCESS_KEY_ID,
        aws_secret_access_key=TIGRIS_SECRET_ACCESS_KEY,
        region_name=TIGRIS_REGION,
        config=cfg,
    )


def put_pdf(sha256: str, data: bytes, local_path: Optional[Path] = None) -> Tuple[str, str, Optional[str]]:
    """Persist PDF bytes to Tigris if configured, else local filesystem.

    Returns (storage_ref, backend_used, sanitized_warning):
      - backend_used is 'tigris' or 'local'
      - On Tigris connectivity/service failure, gracefully falls back to local_path
        (or UPLOAD_DIR) and returns a sanitized warning string without secrets.
    """
    fallback_path = local_path or (UPLOAD_DIR / f"{sha256}.pdf")
    if not fallback_path.exists():
        fallback_path.write_bytes(data)

    if not is_tigris_configured():
        return str(fallback_path), "local", None

    key = tigris_key_for_sha256(sha256)
    ref = f"{TIGRIS_SCHEME}{key}"
    try:
        client = _get_tigris_client()
        # Idempotent check: skip re-upload if this exact SHA-256 object already exists
        already_present = False
        try:
            client.head_object(Bucket=TIGRIS_BUCKET, Key=key)
            already_present = True
        except Exception as head_exc:
            if not _is_not_found_client_error(head_exc):
                raise

        if not already_present:
            client.put_object(
                Bucket=TIGRIS_BUCKET,
                Key=key,
                Body=data,
                ContentType="application/pdf",
            )
        return ref, "tigris", None
    except Exception as exc:
        err_name = type(exc).__name__
        log.warning("Tigris upload failed (%s); falling back to local storage", err_name)
        return str(fallback_path), "local", f"Tigris unavailable ({err_name}); stored locally"


def open_tigris_stream(ref: str) -> Tuple[Iterator[bytes], Optional[int]]:
    """Open a streaming iterator over a Tigris PDF object.

    Refuses non-`tigris://` references (including legacy `r2://` refs) so old records
    are never silently queried against Tigris.

    Eagerly reads only the first 64 KB chunk before returning so initial read/timeout
    failures convert into `StorageUnavailableError` (HTTP 503) before response headers
    are sent, while streaming the remaining chunks without full-file buffering.
    """
    if not is_tigris_ref(ref):
        raise ValueError("open_tigris_stream requires a tigris:// reference")
    if not is_tigris_configured():
        raise StorageUnavailableError("Tigris object storage is not configured on this server.")

    key = parse_tigris_key(ref)
    try:
        client = _get_tigris_client()
        resp = client.get_object(Bucket=TIGRIS_BUCKET, Key=key)
    except Exception as exc:
        if _is_not_found_client_error(exc):
            raise StorageNotFoundError("PDF object not found in object storage.") from exc
        log.warning("Tigris fetch failed (%s)", type(exc).__name__)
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
        log.warning("Tigris stream initial read failed (%s)", type(exc).__name__)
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
            log.warning("Tigris stream read failed (%s)", type(exc).__name__)
            raise StorageUnavailableError("Temporary object storage error while streaming PDF.") from exc
        finally:
            _close_body(body)

    return _chunk_iter(), content_length
