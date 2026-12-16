"""Manuelle Topologie-Kanten; Netzwerk-Clients aus dem Scan (ohne MAC, mit offenen Ports).

Revision ID: 0008_topology_scan
Revises: 0007_snmp_v1
Erstellt: 2026-12-16
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0008_topology_scan"
down_revision: str | None = "0007_snmp_v1"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "topology_edge",
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("source_asset_id", sa.UUID(), nullable=False),
        sa.Column("target_asset_id", sa.UUID(), nullable=False),
        sa.Column("label", sa.String(length=100), nullable=True),
        sa.Column("created_by", sa.UUID(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "source_asset_id <> target_asset_id", name=op.f("ck_topology_edge_not_self")
        ),
        sa.ForeignKeyConstraint(
            ["source_asset_id"],
            ["asset.id"],
            name=op.f("fk_topology_edge_source_asset_id_asset"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["target_asset_id"],
            ["asset.id"],
            name=op.f("fk_topology_edge_target_asset_id_asset"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["created_by"],
            ["app_user.id"],
            name=op.f("fk_topology_edge_created_by_app_user"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_topology_edge")),
        sa.UniqueConstraint("source_asset_id", "target_asset_id", name="uq_topology_edge_pair"),
    )
    op.create_index(op.f("ix_topology_edge_source_asset_id"), "topology_edge", ["source_asset_id"])
    op.create_index(op.f("ix_topology_edge_target_asset_id"), "topology_edge", ["target_asset_id"])
    op.alter_column("network_client", "mac", existing_type=postgresql.MACADDR(), nullable=True)
    op.add_column(
        "network_client",
        sa.Column(
            "open_ports", postgresql.ARRAY(sa.Integer()), server_default="{}", nullable=False
        ),
    )
    op.create_index("ix_network_client_address", "network_client", ["address"])


def downgrade() -> None:
    op.drop_index("ix_network_client_address", table_name="network_client")
    op.drop_column("network_client", "open_ports")
    op.execute("DELETE FROM network_client WHERE mac IS NULL")
    op.alter_column("network_client", "mac", existing_type=postgresql.MACADDR(), nullable=False)
    op.drop_index(op.f("ix_topology_edge_target_asset_id"), table_name="topology_edge")
    op.drop_index(op.f("ix_topology_edge_source_asset_id"), table_name="topology_edge")
    op.drop_table("topology_edge")
