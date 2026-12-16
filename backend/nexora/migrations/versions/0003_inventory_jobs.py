"""Bestand (Assets, Netze, Schnittstellen, Historie) und Job-Engine.

Revision ID: 0003_inventory_jobs
Revises: 0002_auth
Erstellt: 2026-12-16
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0003_inventory_jobs"
down_revision: str | None = "0002_auth"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "asset",
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column(
            "asset_type",
            sa.Enum(
                "pve_node",
                "lxc",
                "vm",
                "pbs",
                "server",
                "nas",
                "router",
                "firewall",
                "switch",
                "access_point",
                "home_assistant",
                "client",
                "printer",
                "iot",
                "other",
                name="asset_type",
            ),
            nullable=False,
        ),
        sa.Column(
            "status",
            sa.Enum("active", "inactive", "missing", "retired", name="asset_status"),
            server_default="active",
            nullable=False,
        ),
        sa.Column("parent_id", sa.UUID(), nullable=True),
        sa.Column("hostname", sa.String(length=253), nullable=True),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("location", sa.String(length=200), nullable=True),
        sa.Column("manufacturer", sa.String(length=100), nullable=True),
        sa.Column("model", sa.String(length=100), nullable=True),
        sa.Column("serial_number", sa.String(length=100), nullable=True),
        sa.Column(
            "tags", postgresql.ARRAY(sa.String(length=50)), server_default="{}", nullable=False
        ),
        sa.Column(
            "source",
            sa.Enum("manual", "discovery", name="record_source"),
            server_default="manual",
            nullable=False,
        ),
        sa.Column(
            "locked_fields",
            postgresql.ARRAY(sa.String(length=50)),
            server_default="{}",
            nullable=False,
        ),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=True),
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
            "parent_id IS NULL OR parent_id <> id", name=op.f("ck_asset_not_own_parent")
        ),
        sa.ForeignKeyConstraint(
            ["parent_id"], ["asset.id"], name=op.f("fk_asset_parent_id_asset"), ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_asset")),
    )
    op.create_index("ix_asset_name", "asset", ["name"], unique=False)
    op.create_index("ix_asset_parent_id", "asset", ["parent_id"], unique=False)
    op.create_index("ix_asset_tags", "asset", ["tags"], unique=False, postgresql_using="gin")
    op.create_table(
        "change_event",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column(
            "occurred_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("object_type", sa.String(length=30), nullable=False),
        sa.Column("object_id", sa.String(length=100), nullable=False),
        sa.Column("asset_id", sa.UUID(), nullable=True),
        sa.Column("action", sa.String(length=20), nullable=False),
        sa.Column(
            "changes", postgresql.JSONB(astext_type=sa.Text()), server_default="{}", nullable=False
        ),
        sa.Column("source", sa.Enum("manual", "discovery", name="record_source"), nullable=False),
        sa.Column("user_id", sa.UUID(), nullable=True),
        sa.Column("username", sa.String(length=63), nullable=True),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_change_event")),
    )
    op.create_index("ix_change_event_asset_id", "change_event", ["asset_id"], unique=False)
    op.create_index(
        "ix_change_event_object", "change_event", ["object_type", "object_id"], unique=False
    )
    op.create_table(
        "job_schedule",
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("kind", sa.String(length=80), nullable=False),
        sa.Column(
            "payload", postgresql.JSONB(astext_type=sa.Text()), server_default="{}", nullable=False
        ),
        sa.Column("interval_seconds", sa.Integer(), nullable=False),
        sa.Column("enabled", sa.Boolean(), server_default="true", nullable=False),
        sa.Column("last_enqueued_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("interval_seconds >= 60", name=op.f("ck_job_schedule_interval_min")),
        sa.PrimaryKeyConstraint("name", name=op.f("pk_job_schedule")),
    )
    op.create_table(
        "network",
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("vlan_id", sa.Integer(), nullable=True),
        sa.Column("cidr", postgresql.CIDR(), nullable=False),
        sa.Column("gateway", postgresql.INET(), nullable=True),
        sa.Column("purpose", sa.String(length=200), nullable=True),
        sa.Column("description", sa.Text(), nullable=True),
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
            "vlan_id IS NULL OR vlan_id BETWEEN 1 AND 4094", name=op.f("ck_network_vlan_range")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_network")),
        sa.UniqueConstraint("cidr", name="uq_network_cidr"),
    )
    op.create_table(
        "worker_heartbeat",
        sa.Column("worker_id", sa.String(length=100), nullable=False),
        sa.Column("hostname", sa.String(length=253), nullable=False),
        sa.Column("pid", sa.Integer(), nullable=False),
        sa.Column("version", sa.String(length=50), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("current_job_id", sa.UUID(), nullable=True),
        sa.PrimaryKeyConstraint("worker_id", name=op.f("pk_worker_heartbeat")),
    )
    op.create_table(
        "asset_fact",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("asset_id", sa.UUID(), nullable=False),
        sa.Column("key", sa.String(length=64), nullable=False),
        sa.Column("value", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("source", sa.Enum("manual", "discovery", name="record_source"), nullable=False),
        sa.Column(
            "collected_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "key ~ '^[a-z][a-z0-9_.]{0,63}$'", name=op.f("ck_asset_fact_key_format")
        ),
        sa.ForeignKeyConstraint(
            ["asset_id"],
            ["asset.id"],
            name=op.f("fk_asset_fact_asset_id_asset"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_asset_fact")),
        sa.UniqueConstraint("asset_id", "key", name="uq_asset_fact_asset_id_key"),
    )
    op.create_table(
        "asset_identity",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("asset_id", sa.UUID(), nullable=False),
        sa.Column(
            "kind",
            sa.Enum("mac", "serial", "hostname", "machine_id", "vmid", name="identity_kind"),
            nullable=False,
        ),
        sa.Column("value", sa.String(length=253), nullable=False),
        sa.Column("source", sa.Enum("manual", "discovery", name="record_source"), nullable=False),
        sa.ForeignKeyConstraint(
            ["asset_id"],
            ["asset.id"],
            name=op.f("fk_asset_identity_asset_id_asset"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_asset_identity")),
        sa.UniqueConstraint("kind", "value", name="uq_asset_identity_kind_value"),
    )
    op.create_index(
        op.f("ix_asset_identity_asset_id"), "asset_identity", ["asset_id"], unique=False
    )
    op.create_table(
        "interface",
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("asset_id", sa.UUID(), nullable=False),
        sa.Column("name", sa.String(length=64), nullable=False),
        sa.Column("mac", postgresql.MACADDR(), nullable=True),
        sa.Column("mtu", sa.Integer(), nullable=True),
        sa.Column("vlan_ids", postgresql.ARRAY(sa.Integer()), server_default="{}", nullable=False),
        sa.Column("bridge", sa.String(length=64), nullable=True),
        sa.Column("description", sa.String(length=200), nullable=True),
        sa.Column(
            "source",
            sa.Enum("manual", "discovery", name="record_source"),
            server_default="manual",
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "mtu IS NULL OR mtu BETWEEN 68 AND 65535", name=op.f("ck_interface_mtu_range")
        ),
        sa.ForeignKeyConstraint(
            ["asset_id"], ["asset.id"], name=op.f("fk_interface_asset_id_asset"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_interface")),
        sa.UniqueConstraint("asset_id", "name", name="uq_interface_asset_id_name"),
    )
    op.create_index(op.f("ix_interface_asset_id"), "interface", ["asset_id"], unique=False)
    op.create_table(
        "ip_address",
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("interface_id", sa.UUID(), nullable=False),
        sa.Column("address", postgresql.INET(), nullable=False),
        sa.Column("network_id", sa.UUID(), nullable=True),
        sa.Column("is_primary", sa.Boolean(), server_default="false", nullable=False),
        sa.Column(
            "source",
            sa.Enum("manual", "discovery", name="record_source"),
            server_default="manual",
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["interface_id"],
            ["interface.id"],
            name=op.f("fk_ip_address_interface_id_interface"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["network_id"],
            ["network.id"],
            name=op.f("fk_ip_address_network_id_network"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_ip_address")),
        sa.UniqueConstraint("interface_id", "address", name="uq_ip_address_interface_id_address"),
    )
    op.create_index("ix_ip_address_address", "ip_address", ["address"], unique=False)
    op.create_index(
        op.f("ix_ip_address_interface_id"), "ip_address", ["interface_id"], unique=False
    )
    op.create_index(op.f("ix_ip_address_network_id"), "ip_address", ["network_id"], unique=False)
    op.create_table(
        "job",
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("kind", sa.String(length=80), nullable=False),
        sa.Column(
            "payload", postgresql.JSONB(astext_type=sa.Text()), server_default="{}", nullable=False
        ),
        sa.Column(
            "status",
            sa.Enum(
                "queued",
                "running",
                "succeeded",
                "failed",
                "cancelled",
                "interrupted",
                name="job_status",
            ),
            server_default="queued",
            nullable=False,
        ),
        sa.Column("priority", sa.Integer(), server_default="0", nullable=False),
        sa.Column("dedupe_key", sa.String(length=200), nullable=True),
        sa.Column("idempotent", sa.Boolean(), nullable=False),
        sa.Column("attempts", sa.Integer(), server_default="0", nullable=False),
        sa.Column("max_attempts", sa.Integer(), server_default="3", nullable=False),
        sa.Column(
            "run_after", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.Column("worker_id", sa.String(length=100), nullable=True),
        sa.Column("lease_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cancel_requested", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("progress", sa.Integer(), server_default="0", nullable=False),
        sa.Column("result", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("created_by", sa.UUID(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "attempts >= 0 AND max_attempts >= 1", name=op.f("ck_job_attempts_valid")
        ),
        sa.CheckConstraint("progress BETWEEN 0 AND 100", name=op.f("ck_job_progress_range")),
        sa.ForeignKeyConstraint(
            ["created_by"],
            ["app_user.id"],
            name=op.f("fk_job_created_by_app_user"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_job")),
    )
    op.create_index(
        "ix_job_claim",
        "job",
        ["priority", "run_after"],
        unique=False,
        postgresql_where=sa.text("status = 'queued'"),
    )
    op.create_index("ix_job_status_created", "job", ["status", "created_at"], unique=False)
    op.create_index(
        "uq_job_active_dedupe",
        "job",
        ["dedupe_key"],
        unique=True,
        postgresql_where=sa.text("status IN ('queued', 'running') AND dedupe_key IS NOT NULL"),
    )
    op.create_table(
        "job_log",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("job_id", sa.UUID(), nullable=False),
        sa.Column(
            "logged_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.Column("level", sa.String(length=10), nullable=False),
        sa.Column("message", sa.Text(), nullable=False),
        sa.ForeignKeyConstraint(
            ["job_id"], ["job.id"], name=op.f("fk_job_log_job_id_job"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_job_log")),
    )
    op.create_index(op.f("ix_job_log_job_id"), "job_log", ["job_id"], unique=False)

    # Historie ist nur anhängbar (wie das Audit-Log).
    op.execute(
        """
        CREATE FUNCTION change_event_immutable() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            RAISE EXCEPTION 'change_event ist nur anhängbar (% nicht erlaubt)', TG_OP
                USING ERRCODE = 'insufficient_privilege';
        END;
        $$;
        """
    )
    op.execute(
        """
        CREATE TRIGGER change_event_no_update_delete
        BEFORE UPDATE OR DELETE OR TRUNCATE ON change_event
        FOR EACH STATEMENT EXECUTE FUNCTION change_event_immutable();
        """
    )

    # Wartungsjobs des Systems
    op.execute(
        """
        INSERT INTO job_schedule (name, kind, interval_seconds) VALUES
            ('wartung.sitzungen', 'maintenance.purge_sessions', 900),
            ('wartung.jobs', 'maintenance.purge_jobs', 86400)
        """
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_job_log_job_id"), table_name="job_log")
    op.drop_table("job_log")
    op.drop_index(
        "uq_job_active_dedupe",
        table_name="job",
        postgresql_where=sa.text("status IN ('queued', 'running') AND dedupe_key IS NOT NULL"),
    )
    op.drop_index("ix_job_status_created", table_name="job")
    op.drop_index("ix_job_claim", table_name="job", postgresql_where=sa.text("status = 'queued'"))
    op.drop_table("job")
    op.drop_index(op.f("ix_ip_address_network_id"), table_name="ip_address")
    op.drop_index(op.f("ix_ip_address_interface_id"), table_name="ip_address")
    op.drop_index("ix_ip_address_address", table_name="ip_address")
    op.drop_table("ip_address")
    op.drop_index(op.f("ix_interface_asset_id"), table_name="interface")
    op.drop_table("interface")
    op.drop_index(op.f("ix_asset_identity_asset_id"), table_name="asset_identity")
    op.drop_table("asset_identity")
    op.drop_table("asset_fact")
    op.drop_table("worker_heartbeat")
    op.drop_table("network")
    op.drop_table("job_schedule")
    op.drop_index("ix_change_event_object", table_name="change_event")
    op.drop_index("ix_change_event_asset_id", table_name="change_event")
    op.execute("DROP TRIGGER IF EXISTS change_event_no_update_delete ON change_event")
    op.drop_table("change_event")
    op.drop_index("ix_asset_tags", table_name="asset", postgresql_using="gin")
    op.drop_index("ix_asset_parent_id", table_name="asset")
    op.drop_index("ix_asset_name", table_name="asset")
    op.drop_table("asset")
    op.execute("DROP FUNCTION IF EXISTS change_event_immutable()")
    for enum_name in ("job_status", "identity_kind", "record_source", "asset_status", "asset_type"):
        op.execute(f"DROP TYPE IF EXISTS {enum_name}")
