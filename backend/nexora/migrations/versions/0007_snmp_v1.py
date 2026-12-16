"""SNMP-Profile: Version 1 zulassen (ältere Geräte wie viele Drucker).

Revision ID: 0007_snmp_v1
Revises: 0006_netdev
Erstellt: 2026-12-16
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0007_snmp_v1"
down_revision: str | None = "0006_netdev"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.drop_constraint(op.f("ck_snmp_profile_version_values"), "snmp_profile", type_="check")
    op.create_check_constraint(
        op.f("ck_snmp_profile_version_values"), "snmp_profile", "snmp_version IN ('1', '2c', '3')"
    )


def downgrade() -> None:
    # v1-Profile vorher auf v2c umstellen, sonst scheitert die alte Bedingung
    op.execute("UPDATE snmp_profile SET snmp_version = '2c' WHERE snmp_version = '1'")
    op.drop_constraint(op.f("ck_snmp_profile_version_values"), "snmp_profile", type_="check")
    op.create_check_constraint(
        op.f("ck_snmp_profile_version_values"), "snmp_profile", "snmp_version IN ('2c', '3')"
    )
