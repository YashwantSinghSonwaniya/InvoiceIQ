"""Pytest bootstrap: isolates all automated tests to a temporary SQLite database.

Never touches the local dev DB or any production Neon DATABASE_URL.
"""
from __future__ import annotations

import os
import tempfile
from pathlib import Path

_TEST_DIR = Path(tempfile.mkdtemp(prefix="invoiceiq_pytest_"))
os.environ["INVOICEIQ_TEST_MODE"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{_TEST_DIR / 'test.db'}"
os.environ["DATA_DIR"] = str(_TEST_DIR)
os.environ["DEMO_MODE"] = "true"
os.environ["STAGE_MIN_VISIBLE_MS"] = "0"
os.environ["LLM_ENABLED"] = "false"
