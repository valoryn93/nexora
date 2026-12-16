"""Discovery-Quellen (Proxmox VE, PBS) und Freigabeliste.

Revision ID: 0004_discovery
Revises: 0003_inventory_jobs
Erstellt: 2026-12-16
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0004_discovery"
down_revision: str | None = "0003_inventory_jobs"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Neuer Identitätstyp für stabile Schlüssel der Quellen
    op.execute("ALTER TYPE identity_kind ADD VALUE IF NOT EXISTS 'external'")

    op.create_table(
        "discovery_source",
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("kind", sa.Enum("pve", "pbs", name="source_kind"), nullable=False),
        sa.Column("base_url", sa.String(length=300), nullable=False),
        sa.Column("token_id", sa.String(length=200), nullable=False),
        sa.Column("token_secret_id", sa.UUID(), nullable=False),
        sa.Column("tls_mode", sa.Enum("pinned", "system_ca", name="tls_mode"), nullable=False),
        sa.Column("tls_fingerprint", sa.String(length=95), nullable=True),
        sa.Column("enabled", sa.Boolean(), server_default="true", nullable=False),
        sa.Column("interval_minutes", sa.Integer(), server_default="15", nullable=False),
        sa.Column("auto_accept", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("last_run_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "last_status",
            sa.Enum("succeeded", "partial", "failed", name="discovery_run_status"),
            nullable=True,
        ),
        sa.Column("last_message", sa.Text(), nullable=True),
        sa.Column("last_summary", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("version", sa.Integer(), server_default="1", nullable=False),
        sa.CheckConstraint(
            "interval_minutes = 0 OR interval_minutes BETWEEN 5 AND 10080",
            name=op.f("ck_discovery_source_interval_range"),
        ),
        sa.CheckConstraint(
            "tls_mode <> 'pinned' OR tls_fingerprint IS NOT NULL",
            name=op.f("ck_discovery_source_pinned_needs_fingerprint"),
        ),
        sa.ForeignKeyConstraint(
            ["token_secret_id"],
            ["secret.id"],
            name=op.f("fk_discovery_source_token_secret_id_secret"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_discovery_source")),
        sa.UniqueConstraint("name", name="uq_discovery_source_name"),
    )

    op.create_table(
        "discovery_candidate",
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("source_id", sa.UUID(), nullable=False),
        sa.Column("external_key", sa.String(length=253), nullable=False),
        sa.Column("asset_type", sa.String(length=30), nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("observation", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column(
            "status",
            sa.Enum("pending", "ignored", name="candidate_status"),
            server_default="pending",
            nullable=False,
        ),
        sa.Column("suggested_asset_id", sa.UUID(), nullable=True),
        sa.Column("suggestion_reason", sa.String(length=200), nullable=True),
        sa.Column(
            "first_seen_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "last_seen_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["source_id"],
            ["discovery_source.id"],
            name=op.f("fk_discovery_candidate_source_id_discovery_source"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["suggested_asset_id"],
            ["asset.id"],
            name=op.f("fk_discovery_candidate_suggested_asset_id_asset"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_discovery_candidate")),
        sa.UniqueConstraint("external_key", name="uq_discovery_candidate_external_key"),
    )
    op.create_index(op.f("ix_discovery_candidate_source_id"), "discovery_candidate", ["source_id"])
    op.create_index("ix_discovery_candidate_status", "discovery_candidate", ["status"])


def downgrade() -> None:
    op.drop_index("ix_discovery_candidate_status", table_name="discovery_candidate")
    op.drop_index(op.f("ix_discovery_candidate_source_id"), table_name="discovery_candidate")
    op.drop_table("discovery_candidate")
    op.execute("DELETE FROM job_schedule WHERE kind = 'discovery.run'")
    op.drop_table("discovery_source")
    op.execute("DROP TYPE IF EXISTS candidate_status")
    op.execute("DROP TYPE IF EXISTS discovery_run_status")
    op.execute("DROP TYPE IF EXISTS tls_mode")
    op.execute("DROP TYPE IF EXISTS source_kind")
    # Der Enum-Wert 'external' lässt sich in PostgreSQL nicht entfernen; Identitäten
    # dieses Typs werden gelöscht, der Wert bleibt ungenutzt bestehen.
    op.execute("DELETE FROM asset_identity WHERE kind = 'external'")
