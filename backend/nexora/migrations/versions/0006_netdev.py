"""OPNsense-Quellen, SNMP-Profile und -Ziele, Verbindungen, Netzwerk-Clients, Herkunft der Netze.

Revision ID: 0006_netdev
Revises: 0005_ssh
Erstellt: 2026-12-16
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0006_netdev"
down_revision: str | None = "0005_ssh"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _now() -> sa.TextClause:
    return sa.text("now()")


def upgrade() -> None:
    op.execute("ALTER TYPE source_kind ADD VALUE IF NOT EXISTS 'opnsense'")
    record_source = postgresql.ENUM("manual", "discovery", name="record_source", create_type=False)
    op.add_column(
        "network", sa.Column("source", record_source, server_default="manual", nullable=False)
    )
    op.add_column(
        "network",
        sa.Column(
            "locked_fields",
            postgresql.ARRAY(sa.String(length=50)),
            server_default="{}",
            nullable=False,
        ),
    )

    op.create_table(
        "snmp_profile",
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("snmp_version", sa.String(length=2), nullable=False),
        sa.Column("username", sa.String(length=64), nullable=True),
        sa.Column("auth_protocol", sa.String(length=10), nullable=True),
        sa.Column("priv_protocol", sa.String(length=10), nullable=True),
        sa.Column("secret_id", sa.UUID(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=_now(), nullable=False),
        sa.Column("version", sa.Integer(), server_default="1", nullable=False),
        sa.CheckConstraint(
            "snmp_version IN ('2c', '3')", name=op.f("ck_snmp_profile_version_values")
        ),
        sa.CheckConstraint(
            "auth_protocol IS NULL OR auth_protocol IN ('SHA', 'SHA-256', 'SHA-512', 'MD5')",
            name=op.f("ck_snmp_profile_auth_values"),
        ),
        sa.CheckConstraint(
            "priv_protocol IS NULL OR priv_protocol IN ('AES', 'AES-256', 'DES')",
            name=op.f("ck_snmp_profile_priv_values"),
        ),
        sa.ForeignKeyConstraint(
            ["secret_id"],
            ["secret.id"],
            name=op.f("fk_snmp_profile_secret_id_secret"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_snmp_profile")),
        sa.UniqueConstraint("name", name="uq_snmp_profile_name"),
    )
    op.create_table(
        "snmp_target",
        sa.Column("asset_id", sa.UUID(), nullable=False),
        sa.Column("profile_id", sa.UUID(), nullable=False),
        sa.Column("enabled", sa.Boolean(), server_default="true", nullable=False),
        sa.Column("address", postgresql.INET(), nullable=True),
        sa.Column("port", sa.Integer(), server_default="161", nullable=False),
        sa.Column("read_fdb", sa.Boolean(), server_default="true", nullable=False),
        sa.Column("last_run_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_status", sa.String(length=20), nullable=True),
        sa.Column("last_message", sa.Text(), nullable=True),
        sa.Column("version", sa.Integer(), server_default="1", nullable=False),
        sa.CheckConstraint("port BETWEEN 1 AND 65535", name=op.f("ck_snmp_target_port_range")),
        sa.CheckConstraint(
            "last_status IS NULL OR last_status IN ('succeeded','partial','failed')",
            name=op.f("ck_snmp_target_status_values"),
        ),
        sa.ForeignKeyConstraint(
            ["asset_id"],
            ["asset.id"],
            name=op.f("fk_snmp_target_asset_id_asset"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["profile_id"],
            ["snmp_profile.id"],
            name=op.f("fk_snmp_target_profile_id_snmp_profile"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("asset_id", name=op.f("pk_snmp_target")),
    )
    op.create_index(op.f("ix_snmp_target_profile_id"), "snmp_target", ["profile_id"])

    op.create_table(
        "interface_link",
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("interface_id", sa.UUID(), nullable=False),
        sa.Column("kind", sa.String(length=10), nullable=False),
        sa.Column("remote_key", sa.String(length=300), nullable=False),
        sa.Column("remote_asset_id", sa.UUID(), nullable=True),
        sa.Column("remote_interface_id", sa.UUID(), nullable=True),
        sa.Column("remote_name", sa.String(length=255), nullable=True),
        sa.Column("remote_port", sa.String(length=255), nullable=True),
        sa.Column("remote_description", sa.String(length=500), nullable=True),
        sa.Column("remote_mac", postgresql.MACADDR(), nullable=True),
        sa.Column("remote_address", postgresql.INET(), nullable=True),
        sa.Column("vlan_id", sa.Integer(), nullable=True),
        sa.Column("uplink", sa.Boolean(), server_default="false", nullable=False),
        sa.Column(
            "last_seen_at", sa.DateTime(timezone=True), server_default=_now(), nullable=False
        ),
        sa.CheckConstraint("kind IN ('lldp', 'fdb')", name=op.f("ck_interface_link_kind_values")),
        sa.ForeignKeyConstraint(
            ["interface_id"],
            ["interface.id"],
            name=op.f("fk_interface_link_interface_id_interface"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["remote_asset_id"],
            ["asset.id"],
            name=op.f("fk_interface_link_remote_asset_id_asset"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["remote_interface_id"],
            ["interface.id"],
            name=op.f("fk_interface_link_remote_interface_id_interface"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_interface_link")),
        sa.UniqueConstraint("interface_id", "kind", "remote_key", name="uq_interface_link"),
    )
    op.create_index(op.f("ix_interface_link_interface_id"), "interface_link", ["interface_id"])
    op.create_index("ix_interface_link_remote_asset_id", "interface_link", ["remote_asset_id"])

    op.create_table(
        "network_client",
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("mac", postgresql.MACADDR(), nullable=False),
        sa.Column("address", postgresql.INET(), nullable=True),
        sa.Column("hostname", sa.String(length=253), nullable=True),
        sa.Column("vendor", sa.String(length=200), nullable=True),
        sa.Column("interface", sa.String(length=100), nullable=True),
        sa.Column("seen_via", sa.String(length=20), nullable=False),
        sa.Column("source_id", sa.UUID(), nullable=True),
        sa.Column("asset_id", sa.UUID(), nullable=True),
        sa.Column("ignored", sa.Boolean(), server_default="false", nullable=False),
        sa.Column(
            "first_seen_at", sa.DateTime(timezone=True), server_default=_now(), nullable=False
        ),
        sa.Column(
            "last_seen_at", sa.DateTime(timezone=True), server_default=_now(), nullable=False
        ),
        sa.ForeignKeyConstraint(
            ["source_id"],
            ["discovery_source.id"],
            name=op.f("fk_network_client_source_id_discovery_source"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["asset_id"],
            ["asset.id"],
            name=op.f("fk_network_client_asset_id_asset"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_network_client")),
        sa.UniqueConstraint("mac", name="uq_network_client_mac"),
    )
    op.create_index(op.f("ix_network_client_asset_id"), "network_client", ["asset_id"])
    op.create_index("ix_network_client_last_seen", "network_client", ["last_seen_at"])
    op.execute(
        "INSERT INTO job_schedule (name, kind, interval_seconds) "
        "VALUES ('snmp.alle', 'snmp.dispatch', 3600)"
    )


def downgrade() -> None:
    op.execute("DELETE FROM job_schedule WHERE kind IN ('snmp.dispatch', 'snmp.collect')")
    op.drop_index("ix_network_client_last_seen", table_name="network_client")
    op.drop_index(op.f("ix_network_client_asset_id"), table_name="network_client")
    op.drop_table("network_client")
    op.drop_index("ix_interface_link_remote_asset_id", table_name="interface_link")
    op.drop_index(op.f("ix_interface_link_interface_id"), table_name="interface_link")
    op.drop_table("interface_link")
    op.drop_index(op.f("ix_snmp_target_profile_id"), table_name="snmp_target")
    op.drop_table("snmp_target")
    op.drop_table("snmp_profile")
    op.drop_column("network", "locked_fields")
    op.drop_column("network", "source")
    # Quellen vom Typ opnsense entfernen; der Enum-Wert bleibt ungenutzt bestehen.
    op.execute("DELETE FROM discovery_source WHERE kind = 'opnsense'")
