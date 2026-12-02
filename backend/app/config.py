"""Central configuration. All paths are absolute so the server behaves the same
regardless of the working directory it is started from."""
import os
from decimal import Decimal
from pathlib import Path

from dotenv import load_dotenv

BACKEND_DIR = Path(__file__).resolve().parent.parent
# In normal local/dev runs, prefer backend/.env over stale shell environment variables
# (e.g. an old exported GEMINI_API_KEY). In automated tests or container deployments
# without a .env file, process environment variables remain authoritative.
_ENV_FILE = BACKEND_DIR / ".env"
if _ENV_FILE.exists() and os.getenv("INVOICEIQ_TEST_MODE") != "1":
    load_dotenv(_ENV_FILE, override=True)
else:
    load_dotenv(_ENV_FILE, override=False)


def _bool(name: str, default: bool) -> bool:
    return os.getenv(name, str(default)).strip().lower() in {"1", "true", "yes", "on"}


def normalize_database_url(raw_url: str) -> str:
    """Normalize Neon / Render PostgreSQL URLs to SQLAlchemy's psycopg v3 dialect.

    Preserves query parameters such as `sslmode=require` and `channel_binding=require`.
    Leaves SQLite URLs untouched.
    """
    url = (raw_url or "").strip()
    if url.startswith("postgres://"):
        return "postgresql+psycopg://" + url[len("postgres://") :]
    if url.startswith("postgresql://"):
        return "postgresql+psycopg://" + url[len("postgresql://") :]
    return url


DATA_DIR = Path(os.getenv("DATA_DIR", BACKEND_DIR / "data")).resolve()
UPLOAD_DIR = DATA_DIR / "uploads"
INCOMING_DIR = UPLOAD_DIR / "incoming"
SAMPLES_DIR = BACKEND_DIR / "samples"
FRONTEND_DIST = Path(os.getenv("FRONTEND_DIST", BACKEND_DIR.parent / "frontend" / "dist")).resolve()

_DEFAULT_SQLITE_URL = f"sqlite:///{DATA_DIR / 'invoiceiq.db'}"
DATABASE_URL = normalize_database_url(os.getenv("DATABASE_URL") or _DEFAULT_SQLITE_URL)
IS_SQLITE = DATABASE_URL.startswith("sqlite")
IS_POSTGRES = DATABASE_URL.startswith("postgresql")

# File intake limits
MAX_UPLOAD_BYTES = int(os.getenv("MAX_UPLOAD_MB", "10")) * 1024 * 1024
MAX_PAGES = int(os.getenv("MAX_PAGES", "20"))

# Matching policy (overridable per PO)
TOLERANCE_PCT = Decimal(os.getenv("TOLERANCE_PCT", "2"))        # % of remaining PO balance
TOLERANCE_ABS = Decimal(os.getenv("TOLERANCE_ABS", "5000"))     # absolute cap in INR
ARITHMETIC_TOLERANCE = Decimal(os.getenv("ARITHMETIC_TOLERANCE", "1.00"))
DEFAULT_CURRENCY = os.getenv("DEFAULT_CURRENCY", "INR")

# OCR
OCR_MIN_CHARS_PER_PAGE = int(os.getenv("OCR_MIN_CHARS_PER_PAGE", "30"))
OCR_MIN_CONFIDENCE = float(os.getenv("OCR_MIN_CONFIDENCE", "70"))

# LLM extraction (optional: the pipeline falls back to the rule-based parser)
LLM_PROVIDER = os.getenv("LLM_PROVIDER", "gemini").lower()
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip()
LLM_MODEL = os.getenv("LLM_MODEL", "gemini-3.5-flash-lite").strip()
LLM_FALLBACK_MODELS = [
    m.strip()
    for m in os.getenv(
        "LLM_FALLBACK_MODELS",
        "gemini-flash-lite-latest,gemini-3.8-flash,gemini-3.1-flash-lite,gemini-flash-latest",
    ).split(",")
    if m.strip()
]
LLM_TIMEOUT_SECONDS = float(os.getenv("LLM_TIMEOUT_SECONDS", "20"))
LLM_ENABLED = _bool("LLM_ENABLED", True) and bool(GEMINI_API_KEY)

# Startup & demo behaviour
AUTO_SEED_DEMO = _bool("AUTO_SEED_DEMO", True)
DEMO_MODE = _bool("DEMO_MODE", True)
DEMO_KEY = os.getenv("DEMO_KEY", "").strip()  # if set, required for /api/admin/reset-demo
ALLOW_DESTRUCTIVE_RESET = _bool("ALLOW_DESTRUCTIVE_RESET", False)
# Minimum time a stage stays visible in the live view. Only delays *publishing*
# the next stage; the real measured duration of every stage is stored and shown.
STAGE_MIN_VISIBLE_MS = int(os.getenv("STAGE_MIN_VISIBLE_MS", "450" if DEMO_MODE else "0"))

# Tigris Object Storage (S3-compatible private bucket; optional — falls back to local disk)
TIGRIS_ENDPOINT_URL = os.getenv("TIGRIS_ENDPOINT_URL", "").strip().rstrip("/")
TIGRIS_ACCESS_KEY_ID = os.getenv("TIGRIS_ACCESS_KEY_ID", "").strip()
TIGRIS_SECRET_ACCESS_KEY = os.getenv("TIGRIS_SECRET_ACCESS_KEY", "").strip()
TIGRIS_BUCKET = os.getenv("TIGRIS_BUCKET", "").strip()
TIGRIS_REGION = os.getenv("TIGRIS_REGION", "auto").strip() or "auto"
TIGRIS_PREFIX = os.getenv("TIGRIS_PREFIX", "invoices").strip().strip("/")
TIGRIS_ENABLED = all([
    TIGRIS_ENDPOINT_URL,
    TIGRIS_ACCESS_KEY_ID,
    TIGRIS_SECRET_ACCESS_KEY,
    TIGRIS_BUCKET,
])

CORS_ORIGINS = [o.strip() for o in os.getenv(
    "CORS_ORIGINS", "http://localhost:5173,http://127.0.0.1:5173").split(",") if o.strip()]

for _d in (DATA_DIR, UPLOAD_DIR, INCOMING_DIR):
    _d.mkdir(parents=True, exist_ok=True)
