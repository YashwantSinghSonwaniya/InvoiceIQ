"""Reference data for the demo: approved-vendor master and open purchase orders.

Usage:  python -m app.seed --reset   (drops & recreates all tables, loads seed data)
"""
import argparse
import logging
from datetime import date
from decimal import Decimal

from app.database import Base, SessionLocal, engine
from app.models import AuditEvent, PurchaseOrder, Vendor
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


def seed(session) -> None:
    by_key = {}
    for v in VENDORS:
        vendor = Vendor(name=v["name"], normalized_name=normalize_company(v["name"]),
                        aliases=v["aliases"], gstin=v["gstin"], status=v["status"])
        session.add(vendor)
        by_key[v["key"]] = vendor
    session.flush()
    for po in PURCHASE_ORDERS:
        session.add(PurchaseOrder(
            po_number=po["po_number"], vendor_id=by_key[po["vendor"]].id,
            amount=Decimal(po["amount"]), description=po["description"],
            status=po.get("status", "open"), issued_on=po["issued_on"]))
    session.add(AuditEvent(actor="system", action="demo_data_seeded",
                           details={"vendors": len(VENDORS), "purchase_orders": len(PURCHASE_ORDERS)}))
    session.commit()


def reset_database() -> None:
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    with SessionLocal() as session:
        seed(session)


def ensure_seeded() -> None:
    Base.metadata.create_all(bind=engine)
    with SessionLocal() as session:
        if session.query(Vendor).count() == 0:
            seed(session)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--reset", action="store_true", help="drop all data and reseed")
    args = parser.parse_args()
    if args.reset:
        reset_database()
        print("Database reset and seeded.")
    else:
        ensure_seeded()
        print("Database ensured.")
