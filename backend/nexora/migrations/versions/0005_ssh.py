"""SSH-Discovery (Schlüssel, Ziele, Pakete) und DNS-Server je Netz.

Revision ID: 0005_ssh
Revises: 0004_discovery
Erstellt: 2026-12-16
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0005_ssh"
down_revision: str | None = "0004_discovery"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "network",
        sa.Column(
            "dns_servers",
            postgresql.ARRAY(postgresql.INET()),
            server_default="{}",
            nullable=False,
        ),
    )
    op.create_table(
        "ssh_identity",
        sa.Column("id", sa.SmallInteger(), nullable=False),
        sa.Column("public_key", sa.Text(), nullable=False),
        sa.Column("fingerprint", sa.String(length=100), nullable=False),
        sa.Column("secret_id", sa.UUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("id = 1", name=op.f("ck_ssh_identity_single_row")),
        sa.ForeignKeyConstraint(
            ["secret_id"],
            ["secret.id"],
            name=op.f("fk_ssh_identity_secret_id_secret"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_ssh_identity")),
    )
    op.create_table(
        "ssh_target",
        sa.Column("asset_id", sa.UUID(), nullable=False),
        sa.Column("enabled", sa.Boolean(), server_default="true", nullable=False),
        sa.Column("address", postgresql.INET(), nullable=True),
        sa.Column("port", sa.Integer(), server_default="22", nullable=False),
        sa.Column("username", sa.String(length=32), server_default="nexora-ro", nullable=False),
        sa.Column("host_key", sa.Text(), nullable=True),
        sa.Column("host_key_fingerprint", sa.String(length=100), nullable=True),
        sa.Column("pending_host_key", sa.Text(), nullable=True),
        sa.Column("pending_fingerprint", sa.String(length=100), nullable=True),
        sa.Column("last_run_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_status", sa.String(length=20), nullable=True),
        sa.Column("last_message", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("version", sa.Integer(), server_default="1", nullable=False),
        sa.CheckConstraint("port BETWEEN 1 AND 65535", name=op.f("ck_ssh_target_port_range")),
        sa.CheckConstraint(
            "username ~ '^[a-z_][a-z0-9_-]{0,31}$'", name=op.f("ck_ssh_target_username_format")
        ),
        sa.CheckConstraint(
            "last_status IS NULL OR last_status IN ('succeeded','partial','failed','hostkey')",
            name=op.f("ck_ssh_target_status_values"),
        ),
        sa.ForeignKeyConstraint(
            ["asset_id"],
            ["asset.id"],
            name=op.f("fk_ssh_target_asset_id_asset"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("asset_id", name=op.f("pk_ssh_target")),
    )
    op.create_table(
        "asset_package",
        sa.Column("asset_id", sa.UUID(), nullable=False),
        sa.Column("name", sa.String(length=128), nullable=False),
        sa.Column("arch", sa.String(length=32), nullable=False),
        sa.Column("version", sa.String(length=128), nullable=False),
        sa.Column("upgradable_to", sa.String(length=128), nullable=True),
        sa.Column("upgrade_origin", sa.String(length=128), nullable=True),
        sa.ForeignKeyConstraint(
            ["asset_id"],
            ["asset.id"],
            name=op.f("fk_asset_package_asset_id_asset"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("asset_id", "name", "arch", name=op.f("pk_asset_package")),
    )
    op.create_index("ix_asset_package_name", "asset_package", ["name"])
    op.execute(
        "INSERT INTO job_schedule (name, kind, interval_seconds) "
        "VALUES ('ssh.alle', 'ssh.dispatch', 3600)"
    )


def downgrade() -> None:
    op.execute("DELETE FROM job_schedule WHERE kind IN ('ssh.dispatch', 'ssh.collect')")
    op.drop_index("ix_asset_package_name", table_name="asset_package")
    op.drop_table("asset_package")
    op.drop_table("ssh_target")
    op.drop_table("ssh_identity")
    op.drop_column("network", "dns_servers")
