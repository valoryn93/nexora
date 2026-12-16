"""Erste Migration: Tabelle app_setting und Installations-ID.

Revision ID: 0001_initial
Revises:
Erstellt: 2026-12-16
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0001_initial"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "app_setting",
        sa.Column("key", sa.String(length=100), nullable=False),
        sa.Column("value", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "key ~ '^[a-z][a-z0-9_.]{1,99}$'", name=op.f("ck_app_setting_key_format")
        ),
        sa.PrimaryKeyConstraint("key", name=op.f("pk_app_setting")),
    )
    # Eindeutige ID dieser Installation (z. B. für Berichte und Diagnose).
    op.execute(
        "INSERT INTO app_setting (key, value) "
        "VALUES ('installation_id', to_jsonb(gen_random_uuid()::text))"
    )


def downgrade() -> None:
    op.drop_table("app_setting")
