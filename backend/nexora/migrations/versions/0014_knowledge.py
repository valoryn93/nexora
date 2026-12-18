"""Standorte, erweiterte Netze und Zugänge, Gerätetyp USV, Vorlagen und Einträge.

Revision ID: 0014_knowledge
Revises: 0013_update_check
Erstellt: 2026-12-18
"""

import json
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from nexora.knowledge.builtin import BUILTIN_TEMPLATES_V1

revision: str = "0014_knowledge"
down_revision: str | None = "0013_update_check"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

NETWORK_KINDS = "'management', 'server', 'clients', 'iot', 'dmz', 'guest', 'vpn', 'wan', 'other'"
ACCESS_CATEGORIES = "'admin', 'service', 'device', 'web', 'provider', 'other'"


def _times(*, updated: bool = True) -> list[sa.Column]:  # type: ignore[type-arg]
    cols = [
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        )
    ]
    if updated:
        cols.append(
            sa.Column(
                "updated_at",
                sa.DateTime(timezone=True),
                server_default=sa.text("now()"),
                nullable=False,
            )
        )
    return cols


def _id() -> sa.Column:  # type: ignore[type-arg]
    return sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False)


def _version() -> sa.Column:  # type: ignore[type-arg]
    return sa.Column("version", sa.Integer(), server_default="1", nullable=False)


def upgrade() -> None:
    # PostgreSQL kann Enum-Werte nicht wieder entfernen; daher IF NOT EXISTS
    op.execute("ALTER TYPE asset_type ADD VALUE IF NOT EXISTS 'ups'")

    op.create_table(
        "site",
        _id(),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column("address", sa.String(300), nullable=True),
        sa.Column("description", sa.Text(), nullable=True),
        *_times(),
        _version(),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_site")),
        sa.UniqueConstraint("name", name="uq_site_name"),
    )

    # Netze
    for column in (
        sa.Column("site_id", sa.UUID(), nullable=True),
        sa.Column("kind", sa.String(20), nullable=True),
        sa.Column("dns_suffix", sa.String(253), nullable=True),
        sa.Column("dhcp_range", sa.String(100), nullable=True),
        sa.Column("ipv6_prefix", postgresql.CIDR(), nullable=True),
    ):
        op.add_column("network", column)
    op.create_foreign_key(
        op.f("fk_network_site_id_site"), "network", "site", ["site_id"], ["id"], ondelete="SET NULL"
    )
    op.create_index("ix_network_site_id", "network", ["site_id"])
    op.create_check_constraint(
        op.f("ck_network_kind_values"), "network", f"kind IS NULL OR kind IN ({NETWORK_KINDS})"
    )

    # Assets
    op.add_column("asset", sa.Column("role", sa.String(200), nullable=True))
    op.add_column("asset", sa.Column("site_id", sa.UUID(), nullable=True))
    op.create_foreign_key(
        op.f("fk_asset_site_id_site"), "asset", "site", ["site_id"], ["id"], ondelete="SET NULL"
    )
    op.create_index("ix_asset_site_id", "asset", ["site_id"])

    # Zugänge
    op.add_column(
        "access_ref",
        sa.Column("category", sa.String(20), server_default="other", nullable=False),
    )
    op.create_check_constraint(
        op.f("ck_access_ref_category_values"), "access_ref", f"category IN ({ACCESS_CATEGORIES})"
    )
    op.create_table(
        "access_secret",
        _id(),
        sa.Column("access_id", sa.UUID(), nullable=False),
        sa.Column("label", sa.String(50), nullable=False),
        sa.Column("secret_id", sa.UUID(), nullable=False),
        *_times(updated=False),
        sa.ForeignKeyConstraint(
            ["access_id"],
            ["access_ref.id"],
            name=op.f("fk_access_secret_access_id_access_ref"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["secret_id"],
            ["secret.id"],
            name=op.f("fk_access_secret_secret_id_secret"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_access_secret")),
        sa.UniqueConstraint("access_id", "label", name="uq_access_secret_label"),
    )
    op.create_index("ix_access_secret_access_id", "access_secret", ["access_id"])

    # Vorlagen und Einträge
    template = op.create_table(
        "doc_template",
        _id(),
        sa.Column("key", sa.String(40), nullable=False),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("icon", sa.String(30), server_default="doc", nullable=False),
        sa.Column(
            "fields", postgresql.JSONB(astext_type=sa.Text()), server_default="[]", nullable=False
        ),
        sa.Column("builtin", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("position", sa.Integer(), server_default="100", nullable=False),
        *_times(),
        _version(),
        sa.CheckConstraint(
            "key ~ '^[a-z][a-z0-9_]{1,39}$'", name=op.f("ck_doc_template_key_format")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_doc_template")),
        sa.UniqueConstraint("key", name="uq_doc_template_key"),
        sa.UniqueConstraint("name", name="uq_doc_template_name"),
    )
    op.create_table(
        "doc_record",
        _id(),
        sa.Column("template_id", sa.UUID(), nullable=False),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("site_id", sa.UUID(), nullable=True),
        sa.Column(
            "values", postgresql.JSONB(astext_type=sa.Text()), server_default="{}", nullable=False
        ),
        sa.Column("pinned", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("updated_by", sa.UUID(), nullable=True),
        *_times(),
        _version(),
        sa.ForeignKeyConstraint(
            ["template_id"],
            ["doc_template.id"],
            name=op.f("fk_doc_record_template_id_doc_template"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["site_id"], ["site.id"], name=op.f("fk_doc_record_site_id_site"), ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["updated_by"],
            ["app_user.id"],
            name=op.f("fk_doc_record_updated_by_app_user"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_doc_record")),
    )
    op.create_index("ix_doc_record_template_id", "doc_record", ["template_id"])
    op.create_index("ix_doc_record_site_id", "doc_record", ["site_id"])
    op.create_index(
        "ix_doc_record_pinned", "doc_record", ["pinned"], postgresql_where=sa.text("pinned")
    )
    op.create_table(
        "doc_record_secret",
        sa.Column("record_id", sa.UUID(), nullable=False),
        sa.Column("field_key", sa.String(40), nullable=False),
        sa.Column("secret_id", sa.UUID(), nullable=False),
        sa.ForeignKeyConstraint(
            ["record_id"],
            ["doc_record.id"],
            name=op.f("fk_doc_record_secret_record_id_doc_record"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["secret_id"],
            ["secret.id"],
            name=op.f("fk_doc_record_secret_secret_id_secret"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("record_id", "field_key", name=op.f("pk_doc_record_secret")),
    )

    op.bulk_insert(
        template,
        [
            {
                "key": t["key"],
                "name": t["name"],
                "description": t["description"],
                "icon": t["icon"],
                "fields": json.loads(json.dumps(t["fields"])),
                "builtin": True,
                "position": (index + 1) * 10,
            }
            for index, t in enumerate(BUILTIN_TEMPLATES_V1)
        ],
    )


def downgrade() -> None:
    # Geheimnisse der Einträge und Zusatzgeheimnisse der Zugänge mitlöschen
    op.execute(
        "DELETE FROM secret WHERE id IN (SELECT secret_id FROM doc_record_secret "
        "UNION SELECT secret_id FROM access_secret)"
    )
    op.drop_table("doc_record_secret")
    op.drop_index("ix_doc_record_pinned", table_name="doc_record")
    op.drop_index("ix_doc_record_site_id", table_name="doc_record")
    op.drop_index("ix_doc_record_template_id", table_name="doc_record")
    op.drop_table("doc_record")
    op.drop_table("doc_template")
    op.drop_index("ix_access_secret_access_id", table_name="access_secret")
    op.drop_table("access_secret")
    op.drop_constraint(op.f("ck_access_ref_category_values"), "access_ref", type_="check")
    op.drop_column("access_ref", "category")
    op.drop_index("ix_asset_site_id", table_name="asset")
    op.drop_constraint(op.f("fk_asset_site_id_site"), "asset", type_="foreignkey")
    op.drop_column("asset", "site_id")
    op.drop_column("asset", "role")
    op.drop_constraint(op.f("ck_network_kind_values"), "network", type_="check")
    op.drop_index("ix_network_site_id", table_name="network")
    op.drop_constraint(op.f("fk_network_site_id_site"), "network", type_="foreignkey")
    for column in ("ipv6_prefix", "dhcp_range", "dns_suffix", "kind", "site_id"):
        op.drop_column("network", column)
    op.drop_table("site")
    # Der Enum-Wert 'ups' bleibt bestehen (PostgreSQL); betroffene Assets werden „Sonstiges“.
    op.execute("UPDATE asset SET asset_type = 'other' WHERE asset_type::text = 'ups'")
