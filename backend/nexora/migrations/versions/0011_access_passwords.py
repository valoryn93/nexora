"""Verschlüsselte Passwörter in Zugängen; Recht „Passwörter abrufen“ je Benutzer.

Revision ID: 0011_access_passwords
Revises: 0010_reports
Erstellt: 2026-12-17
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0011_access_passwords"
down_revision: str | None = "0010_reports"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "app_user",
        sa.Column("can_reveal_secrets", sa.Boolean(), server_default="false", nullable=False),
    )
    op.add_column("access_ref", sa.Column("password_secret_id", sa.UUID(), nullable=True))
    op.create_foreign_key(
        op.f("fk_access_ref_password_secret_id_secret"),
        "access_ref",
        "secret",
        ["password_secret_id"],
        ["id"],
        ondelete="SET NULL",
    )


def downgrade() -> None:
    # Verschlüsselte Passwörter der Zugänge mit entfernen
    op.execute(
        "DELETE FROM secret WHERE id IN "
        "(SELECT password_secret_id FROM access_ref WHERE password_secret_id IS NOT NULL)"
    )
    op.drop_constraint(
        op.f("fk_access_ref_password_secret_id_secret"), "access_ref", type_="foreignkey"
    )
    op.drop_column("access_ref", "password_secret_id")
    op.drop_column("app_user", "can_reveal_secrets")
