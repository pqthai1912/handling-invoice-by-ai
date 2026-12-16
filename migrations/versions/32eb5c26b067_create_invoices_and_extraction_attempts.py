"""Create invoices and extraction attempts.

Revision ID: 32eb5c26b067
Revises: None
"""

from alembic import op
import sqlalchemy as sa


revision = "32eb5c26b067"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "invoices",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("original_filename", sa.String(255), nullable=False),
        sa.Column("storage_key", sa.String(255), nullable=False, unique=True),
        sa.Column("status", sa.String(16), server_default="uploaded", nullable=False),
        sa.Column("vendor_name", sa.String(255)),
        sa.Column("invoice_number", sa.String(100)),
        sa.Column("invoice_date", sa.Date()),
        sa.Column("currency", sa.String(3)),
        sa.Column("subtotal", sa.Numeric(18, 4)),
        sa.Column("tax_amount", sa.Numeric(18, 4)),
        sa.Column("total_amount", sa.Numeric(18, 4)),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.current_timestamp(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.func.current_timestamp(), nullable=False),
        sa.Column("approved_at", sa.DateTime()),
        sa.CheckConstraint(
            "status IN ('uploaded', 'processing', 'needs_review', 'failed', 'approved')",
            name="ck_invoices_status",
        ),
    )
    op.create_table(
        "extraction_attempts",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("invoice_id", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("model_name", sa.String(100), nullable=False),
        sa.Column("raw_result", sa.JSON(none_as_null=True)),
        sa.Column("error_code", sa.String(100)),
        sa.Column("started_at", sa.DateTime(), server_default=sa.func.current_timestamp(), nullable=False),
        sa.Column("finished_at", sa.DateTime()),
        sa.CheckConstraint(
            "status IN ('processing', 'succeeded', 'failed')",
            name="ck_extraction_attempts_status",
        ),
        sa.ForeignKeyConstraint(["invoice_id"], ["invoices.id"]),
    )
    op.create_index("ix_extraction_attempts_invoice_id", "extraction_attempts", ["invoice_id"])


def downgrade() -> None:
    op.drop_table("extraction_attempts")
    op.drop_table("invoices")
