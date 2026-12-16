"""Dokumentation, Dienste, Zugangsreferenzen; Home Assistant als Discovery-Quelle.

Revision ID: 0009_docs_ha
Revises: 0008_topology_scan
Erstellt: 2026-12-16
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0009_docs_ha"
down_revision: str | None = "0008_topology_scan"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _timestamps(update: bool = True) -> list[sa.Column]:  # type: ignore[type-arg]
    columns = [
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
    ]
    if update:
        columns.append(
            sa.Column(
                "updated_at",
                sa.DateTime(timezone=True),
                server_default=sa.text("now()"),
                nullable=False,
            )
        )
    return columns


def upgrade() -> None:
    # Neue Enum-Werte; IF NOT EXISTS, weil PostgreSQL Werte nicht wieder entfernen kann
    op.execute("ALTER TYPE source_kind ADD VALUE IF NOT EXISTS 'homeassistant'")
    op.execute("ALTER TYPE tls_mode ADD VALUE IF NOT EXISTS 'none'")

    op.create_table(
        "asset_doc",
        sa.Column("asset_id", sa.UUID(), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("updated_by", sa.UUID(), nullable=True),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("version", sa.Integer(), server_default="1", nullable=False),
        sa.ForeignKeyConstraint(
            ["asset_id"], ["asset.id"], name=op.f("fk_asset_doc_asset_id_asset"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["updated_by"],
            ["app_user.id"],
            name=op.f("fk_asset_doc_updated_by_app_user"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("asset_id", name=op.f("pk_asset_doc")),
    )
    op.create_table(
        "service",
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("asset_id", sa.UUID(), nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("url", sa.String(length=500), nullable=True),
        sa.Column("port", sa.Integer(), nullable=True),
        sa.Column("protocol", sa.String(length=10), nullable=True),
        sa.Column("description", sa.Text(), nullable=True),
        *_timestamps(),
        sa.Column("version", sa.Integer(), server_default="1", nullable=False),
        sa.CheckConstraint(
            "port IS NULL OR port BETWEEN 1 AND 65535", name=op.f("ck_service_port_range")
        ),
        sa.CheckConstraint(
            "protocol IS NULL OR protocol IN ('tcp', 'udp', 'http', 'https')",
            name=op.f("ck_service_protocol_values"),
        ),
        sa.ForeignKeyConstraint(
            ["asset_id"], ["asset.id"], name=op.f("fk_service_asset_id_asset"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_service")),
        sa.UniqueConstraint("asset_id", "name", name="uq_service_asset_name"),
    )
    op.create_index("ix_service_asset_id", "service", ["asset_id"])
    op.create_table(
        "access_ref",
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("asset_id", sa.UUID(), nullable=True),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("username", sa.String(length=200), nullable=True),
        sa.Column("url", sa.String(length=500), nullable=True),
        sa.Column("storage_location", sa.String(length=200), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        *_timestamps(),
        sa.Column("version", sa.Integer(), server_default="1", nullable=False),
        sa.ForeignKeyConstraint(
            ["asset_id"],
            ["asset.id"],
            name=op.f("fk_access_ref_asset_id_asset"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_access_ref")),
    )
    op.create_index("ix_access_ref_asset_id", "access_ref", ["asset_id"])


def downgrade() -> None:
    op.drop_index("ix_access_ref_asset_id", table_name="access_ref")
    op.drop_table("access_ref")
    op.drop_index("ix_service_asset_id", table_name="service")
    op.drop_table("service")
    op.drop_table("asset_doc")
    # Die Enum-Werte bleiben bestehen; Quellen, die sie nutzen, werden entfernt.
    op.execute("DELETE FROM discovery_source WHERE kind = 'homeassistant' OR tls_mode = 'none'")
