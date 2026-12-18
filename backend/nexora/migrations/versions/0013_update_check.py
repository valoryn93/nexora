"""Tägliche Prüfung auf neue Nexora-Versionen.

Revision ID: 0013_update_check
Revises: 0012_connected_to
Erstellt: 2026-12-18
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0013_update_check"
down_revision: str | None = "0012_connected_to"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        "INSERT INTO job_schedule (name, kind, interval_seconds) "
        "VALUES ('update.pruefen', 'update.check', 86400) ON CONFLICT (name) DO NOTHING"
    )


def downgrade() -> None:
    op.execute("DELETE FROM job_schedule WHERE kind = 'update.check'")
    op.execute("DELETE FROM app_setting WHERE key IN ('update.latest', 'update.token_secret_id')")
    op.execute("DELETE FROM secret WHERE purpose = 'update.github_token'")
