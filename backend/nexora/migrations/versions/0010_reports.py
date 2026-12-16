"""PDF-Berichte; wöchentlicher Gesamtbericht als Zeitplan.

Revision ID: 0010_reports
Revises: 0009_docs_ha
Erstellt: 2026-12-16
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0010_reports"
down_revision: str | None = "0009_docs_ha"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "report",
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("scope", sa.String(length=10), nullable=False),
        sa.Column("asset_id", sa.UUID(), nullable=True),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("filename", sa.String(length=210), nullable=False),
        sa.Column("size_bytes", sa.BigInteger(), nullable=False),
        sa.Column("created_by", sa.UUID(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("scope IN ('all', 'asset')", name=op.f("ck_report_scope_values")),
        sa.CheckConstraint(
            "filename ~ '^[A-Za-z0-9._-]{1,200}\\.pdf$'", name=op.f("ck_report_filename_format")
        ),
        sa.ForeignKeyConstraint(
            ["asset_id"], ["asset.id"], name=op.f("fk_report_asset_id_asset"), ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["created_by"],
            ["app_user.id"],
            name=op.f("fk_report_created_by_app_user"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_report")),
        sa.UniqueConstraint("filename", name=op.f("uq_report_filename")),
    )
    op.create_index(op.f("ix_report_created_at"), "report", ["created_at"])
    # Wöchentlicher Gesamtbericht
    op.execute(
        "INSERT INTO job_schedule (name, kind, interval_seconds) "
        "VALUES ('bericht.gesamt', 'report.scheduled', 604800) ON CONFLICT (name) DO NOTHING"
    )


def downgrade() -> None:
    op.execute("DELETE FROM job_schedule WHERE kind = 'report.scheduled'")
    op.drop_index(op.f("ix_report_created_at"), table_name="report")
    op.drop_table("report")
