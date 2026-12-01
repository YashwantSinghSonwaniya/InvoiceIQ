"""Baseline InvoiceIQ schema (compatible with both PostgreSQL / Neon and SQLite)."""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "0001_initial_schema"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "vendors",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("normalized_name", sa.String(), nullable=False),
        sa.Column("aliases", sa.JSON(), nullable=True),
        sa.Column("gstin", sa.String(), nullable=True, unique=True),
        sa.Column("status", sa.String(), nullable=False, server_default="approved"),
        sa.Column("default_currency", sa.String(), nullable=True, server_default="INR"),
        sa.Column("created_at", sa.DateTime(), nullable=True),
    )
    op.create_index("ix_vendors_normalized_name", "vendors", ["normalized_name"])

    op.create_table(
        "purchase_orders",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("po_number", sa.String(), nullable=False, unique=True),
        sa.Column("vendor_id", sa.Integer(), sa.ForeignKey("vendors.id"), nullable=False),
        sa.Column("description", sa.String(), nullable=True, server_default=""),
        sa.Column("currency", sa.String(), nullable=True, server_default="INR"),
        sa.Column("amount", sa.Numeric(14, 2), nullable=False),
        sa.Column("tolerance_pct", sa.Numeric(6, 2), nullable=True),
        sa.Column("tolerance_abs", sa.Numeric(14, 2), nullable=True),
        sa.Column("status", sa.String(), nullable=True, server_default="open"),
        sa.Column("issued_on", sa.Date(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=True),
    )

    op.create_table(
        "processing_runs",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("filename_original", sa.String(), nullable=False),
        sa.Column("source", sa.String(), nullable=True, server_default="upload"),
        sa.Column("sample_id", sa.String(), nullable=True),
        sa.Column("file_sha256", sa.String(), nullable=True),
        sa.Column("file_path", sa.String(), nullable=True),
        sa.Column("status", sa.String(), nullable=True, server_default="queued"),
        sa.Column("decision", sa.String(), nullable=True),
        sa.Column("headline", sa.String(), nullable=True),
        sa.Column("explanation", sa.Text(), nullable=True),
        sa.Column("reasons", sa.JSON(), nullable=True),
        sa.Column("invoice_id", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=True),
        sa.Column("started_at", sa.DateTime(), nullable=True),
        sa.Column("finished_at", sa.DateTime(), nullable=True),
        sa.Column("duration_ms", sa.Integer(), nullable=True),
    )
    op.create_index("ix_processing_runs_file_sha256", "processing_runs", ["file_sha256"])

    op.create_table(
        "run_steps",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("run_id", sa.String(), sa.ForeignKey("processing_runs.id"), nullable=False),
        sa.Column("seq", sa.Integer(), nullable=False),
        sa.Column("stage_key", sa.String(), nullable=False),
        sa.Column("label", sa.String(), nullable=False),
        sa.Column("status", sa.String(), nullable=True, server_default="pending"),
        sa.Column("summary", sa.String(), nullable=True, server_default=""),
        sa.Column("details", sa.JSON(), nullable=True),
        sa.Column("started_at", sa.DateTime(), nullable=True),
        sa.Column("duration_ms", sa.Integer(), nullable=True),
        sa.Column("updated_at", sa.DateTime(), nullable=True),
    )
    op.create_index("ix_run_steps_run_id", "run_steps", ["run_id"])

    op.create_table(
        "invoices",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("run_id", sa.String(), sa.ForeignKey("processing_runs.id"), nullable=False),
        sa.Column("vendor_id", sa.Integer(), sa.ForeignKey("vendors.id"), nullable=True),
        sa.Column("vendor_name_raw", sa.String(), nullable=True),
        sa.Column("vendor_gstin", sa.String(), nullable=True),
        sa.Column("invoice_number", sa.String(), nullable=True),
        sa.Column("invoice_number_norm", sa.String(), nullable=True),
        sa.Column("invoice_date", sa.Date(), nullable=True),
        sa.Column("due_date", sa.Date(), nullable=True),
        sa.Column("currency", sa.String(), nullable=True, server_default="INR"),
        sa.Column("subtotal", sa.Numeric(14, 2), nullable=True),
        sa.Column("discount", sa.Numeric(14, 2), nullable=True),
        sa.Column("tax_total", sa.Numeric(14, 2), nullable=True),
        sa.Column("cgst", sa.Numeric(14, 2), nullable=True),
        sa.Column("sgst", sa.Numeric(14, 2), nullable=True),
        sa.Column("igst", sa.Numeric(14, 2), nullable=True),
        sa.Column("round_off", sa.Numeric(14, 2), nullable=True),
        sa.Column("total", sa.Numeric(14, 2), nullable=True),
        sa.Column("tax_inclusive", sa.Boolean(), nullable=True, server_default=sa.false()),
        sa.Column("po_number_raw", sa.String(), nullable=True),
        sa.Column("po_id", sa.Integer(), sa.ForeignKey("purchase_orders.id"), nullable=True),
        sa.Column("po_match_type", sa.String(), nullable=True),
        sa.Column("file_sha256", sa.String(), nullable=True),
        sa.Column("source_type", sa.String(), nullable=True),
        sa.Column("extraction_method", sa.String(), nullable=True),
        sa.Column("decision", sa.String(), nullable=True),
        sa.Column("status", sa.String(), nullable=True),
        sa.Column("is_duplicate", sa.Boolean(), nullable=True, server_default=sa.false()),
        sa.Column("duplicate_of_id", sa.Integer(), sa.ForeignKey("invoices.id"), nullable=True),
        sa.Column("reviewed_by", sa.String(), nullable=True),
        sa.Column("review_comment", sa.Text(), nullable=True),
        sa.Column("reviewed_at", sa.DateTime(), nullable=True),
        sa.Column("is_archived", sa.Boolean(), nullable=True, server_default=sa.false()),
        sa.Column("created_at", sa.DateTime(), nullable=True),
    )
    op.create_index("ix_invoices_invoice_number_norm", "invoices", ["invoice_number_norm"])
    op.create_index("ix_invoices_file_sha256", "invoices", ["file_sha256"])
    op.create_index("ix_invoices_status", "invoices", ["status"])

    op.create_table(
        "invoice_lines",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("invoice_id", sa.Integer(), sa.ForeignKey("invoices.id"), nullable=False),
        sa.Column("line_no", sa.Integer(), nullable=True),
        sa.Column("description", sa.String(), nullable=True),
        sa.Column("quantity", sa.Numeric(14, 3), nullable=True),
        sa.Column("unit_price", sa.Numeric(14, 2), nullable=True),
        sa.Column("amount", sa.Numeric(14, 2), nullable=True),
    )

    op.create_table(
        "audit_events",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("run_id", sa.String(), sa.ForeignKey("processing_runs.id"), nullable=True),
        sa.Column("invoice_id", sa.Integer(), sa.ForeignKey("invoices.id"), nullable=True),
        sa.Column("actor", sa.String(), nullable=False, server_default="system"),
        sa.Column("action", sa.String(), nullable=False),
        sa.Column("from_status", sa.String(), nullable=True),
        sa.Column("to_status", sa.String(), nullable=True),
        sa.Column("details", sa.JSON(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=True),
    )
    op.create_index("ix_audit_events_run_id", "audit_events", ["run_id"])
    op.create_index("ix_audit_events_invoice_id", "audit_events", ["invoice_id"])

    op.create_table(
        "extraction_cache",
        sa.Column("file_sha256", sa.String(), primary_key=True),
        sa.Column("method", sa.String(), primary_key=True),
        sa.Column("payload", sa.JSON(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=True),
    )


def downgrade() -> None:
    op.drop_table("extraction_cache")
    op.drop_index("ix_audit_events_invoice_id", table_name="audit_events")
    op.drop_index("ix_audit_events_run_id", table_name="audit_events")
    op.drop_table("audit_events")
    op.drop_table("invoice_lines")
    op.drop_index("ix_invoices_status", table_name="invoices")
    op.drop_index("ix_invoices_file_sha256", table_name="invoices")
    op.drop_index("ix_invoices_invoice_number_norm", table_name="invoices")
    op.drop_table("invoices")
    op.drop_index("ix_run_steps_run_id", table_name="run_steps")
    op.drop_table("run_steps")
    op.drop_index("ix_processing_runs_file_sha256", table_name="processing_runs")
    op.drop_table("processing_runs")
    op.drop_table("purchase_orders")
    op.drop_index("ix_vendors_normalized_name", table_name="vendors")
    op.drop_table("vendors")
