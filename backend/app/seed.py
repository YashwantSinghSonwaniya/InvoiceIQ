"""Reference data seeding and safe demo reset utilities.

Separates:
- `ensure_seeded()` — safe, idempotent startup seeding (never drops tables or data).
- `reset_demo_data()` — clears demo records cleanly in FK order and reseeds without dropping schema.
- `reset_database()` — drops & recreates tables (SQLite / dev only; blocked on PostgreSQL
  unless ALLOW_DESTRUCTIVE_RESET=true).

Usage:
  python -m app.seed            # idempotent seed if empty
  python -m app.seed --reset    # reset demo data and reseed
"""
from __future__ import annotations

import argparse
import logging
from datetime import date
from decimal import Decimal

from app.config import ALLOW_DESTRUCTIVE_RESET, AUTO_SEED_DEMO, IS_POSTGRES
from app.database import Base, SessionLocal, engine
from app.models import (
    AuditEvent,
    ExtractionCache,
    Invoice,
    InvoiceLine,
    ProcessingRun,
    PurchaseOrder,
    RunStep,
    Vendor,
)
from app.normalize import normalize_company

log = logging.getLogger(__name__)

BUYER = {
    "name": "Acme Manufacturing Pvt Ltd",
    "gstin": "07AAACA1111B1Z3",
    "address": "Plot 42, Okhla Industrial Area Phase II, New Delhi 110020",
}

VENDORS = [
    dict(key="northwind", name="Northwind Traders Pvt Ltd", gstin="07AABCN1234F1Z5",
         aliases=["Northwind", "Northwind Traders"], status="approved"),
    dict(key="apex", name="Apex Office Supplies", gstin="29AAGCA5678K1Z2",
         aliases=["Apex Office Supplies Pvt Ltd", "Apex Supplies"], status="approved"),
    dict(key="bluestone", name="Bluestone Logistics LLP", gstin="27AAJFB9012M1ZQ",
         aliases=["Bluestone Logistics", "Bluestone"], status="approved"),
    dict(key="contoso", name="Contoso Stationers", gstin="24AAECC3456P1Z8",
         aliases=["Contoso Stationery"], status="approved"),
    dict(key="initech", name="Initech Solutions Pvt Ltd", gstin="33AABCI7890Q1Z1",
         aliases=["Initech"], status="blocked"),
]

PURCHASE_ORDERS = [
    dict(po_number="PO-2026-001", vendor="northwind", amount="232100.00",
         description="Office furniture – Q4 workspace refresh", issued_on=date(2026, 11, 3)),
    dict(po_number="PO-2026-002", vendor="northwind", amount="50000.00",
         description="Pantry & housekeeping supplies FY26-27", issued_on=date(2026, 10, 1)),
    dict(po_number="PO-2026-010", vendor="apex", amount="100000.00",
         description="Printer toner & consumables – annual contract", issued_on=date(2026, 9, 15)),
    dict(po_number="PO-2026-011", vendor="bluestone", amount="80000.00",
         description="Freight & warehousing – November", issued_on=date(2026, 11, 1)),
    dict(po_number="PO-2026-004", vendor="contoso", amount="15000.00",
         description="Stationery – admin office", issued_on=date(2026, 11, 10)),
    dict(po_number="PO-2025-087", vendor="initech", amount="300000.00", status="closed",
         description="ERP support retainer (terminated)", issued_on=date(2025, 6, 1)),
]


def seed(session, commit: bool = True) -> None:
    """Idempotent seed: inserts missing reference vendors and POs without duplicating."""
    by_key = {}
    inserted_vendors = 0
    for v in VENDORS:
        existing = session.query(Vendor).filter_by(gstin=v["gstin"]).first()
        if existing:
            by_key[v["key"]] = existing
            continue
        vendor = Vendor(
            name=v["name"],
            normalized_name=normalize_company(v["name"]),
            aliases=v["aliases"],
            gstin=v["gstin"],
            status=v["status"],
        )
        session.add(vendor)
        by_key[v["key"]] = vendor
        inserted_vendors += 1
    session.flush()

    inserted_pos = 0
    for po in PURCHASE_ORDERS:
        if session.query(PurchaseOrder).filter_by(po_number=po["po_number"]).first():
            continue
        session.add(
            PurchaseOrder(
                po_number=po["po_number"],
                vendor_id=by_key[po["vendor"]].id,
                amount=Decimal(po["amount"]),
                description=po["description"],
                status=po.get("status", "open"),
                issued_on=po["issued_on"],
            )
        )
        inserted_pos += 1

    if inserted_vendors or inserted_pos:
        session.add(
            AuditEvent(
                actor="system",
                action="demo_data_seeded",
                details={"vendors": inserted_vendors, "purchase_orders": inserted_pos},
            )
        )
    if commit:
        session.commit()
    else:
        session.flush()


def reset_demo_data() -> None:
    """Clear transactional & demo rows in FK-safe order and reseed inside a single
    atomic transaction without dropping tables or touching schema/alembic_version.
    """
    with SessionLocal() as session:
        try:
            session.query(AuditEvent).delete()
            session.query(InvoiceLine).delete()
            session.query(Invoice).delete()
            session.query(RunStep).delete()
            session.query(ProcessingRun).delete()
            session.query(PurchaseOrder).delete()
            session.query(Vendor).delete()
            session.query(ExtractionCache).delete()
            session.flush()
            seed(session, commit=False)
            session.commit()
        except Exception:
            session.rollback()
            raise


def reset_database() -> None:
    """Drop and recreate all tables. Blocked on PostgreSQL unless ALLOW_DESTRUCTIVE_RESET=true."""
    if IS_POSTGRES and not ALLOW_DESTRUCTIVE_RESET:
        raise RuntimeError(
            "Refusing destructive drop_all on PostgreSQL. "
            "Use reset_demo_data() or set ALLOW_DESTRUCTIVE_RESET=true explicitly."
        )
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    with SessionLocal() as session:
        seed(session)


def ensure_seeded() -> None:
    """Safe startup initialization: creates missing tables (if not migrated yet) and
    idempotently seeds reference vendors/POs when AUTO_SEED_DEMO is enabled.
    Never drops tables or deletes existing data.
    """
    Base.metadata.create_all(bind=engine)
    if not AUTO_SEED_DEMO:
        return
    with SessionLocal() as session:
        if session.query(Vendor).count() == 0:
            seed(session)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--reset", action="store_true", help="clear demo data and reseed")
    args = parser.parse_args()
    if args.reset:
        Base.metadata.create_all(bind=engine)
        reset_demo_data()
        print("Demo data reset and reseeded.")
    else:
        ensure_seeded()
        print("Database ensured.")
