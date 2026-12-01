"""Dual-dialect SQLAlchemy engine & session setup (SQLite local dev + Neon PostgreSQL prod)."""
from __future__ import annotations

from sqlalchemy import create_engine, event
from sqlalchemy.orm import declarative_base, sessionmaker

from app.config import DATABASE_URL, normalize_database_url


def is_sqlite_url(url: str) -> bool:
    return (url or "").startswith("sqlite")


def make_engine(url: str):
    normalized = normalize_database_url(url)
    if is_sqlite_url(normalized):
        eng = create_engine(
            normalized,
            connect_args={"check_same_thread": False, "timeout": 30},
        )

        @event.listens_for(eng, "connect")
        def _sqlite_pragmas(dbapi_connection, _record):
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.execute("PRAGMA journal_mode=WAL")
            cursor.close()

        return eng

    # PostgreSQL / Neon serverless: pool_pre_ping handles scale-to-zero idle disconnects.
    return create_engine(
        normalized,
        pool_pre_ping=True,
        pool_recycle=300,
        pool_size=5,
        max_overflow=10,
    )


engine = make_engine(DATABASE_URL)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, expire_on_commit=False, bind=engine)
Base = declarative_base()


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
