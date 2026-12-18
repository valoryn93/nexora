"""„Verbunden mit“ als eigenes Feld neben „Läuft auf“.

Bisher gab es nur ein übergeordnetes Asset. Zeigte es auf ein Gerät, auf dem nichts
laufen kann (Firewall, Router, Switch …), war die Netzanbindung gemeint. Solche
Zuordnungen wandern nach ``connected_to_id``; „Läuft auf“ übernimmt dann den Host
des bisherigen übergeordneten Geräts und wird für die Discovery wieder freigegeben,
damit sie den tatsächlichen Host nachträgt.

Revision ID: 0012_connected_to
Revises: 0011_access_passwords
Erstellt: 2026-12-18
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0012_connected_to"
down_revision: str | None = "0011_access_passwords"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("asset", sa.Column("connected_to_id", sa.UUID(), nullable=True))
    op.create_foreign_key(
        op.f("fk_asset_connected_to_id_asset"),
        "asset",
        "asset",
        ["connected_to_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index("ix_asset_connected_to_id", "asset", ["connected_to_id"])
    op.create_check_constraint(
        op.f("ck_asset_not_own_connection"),
        "asset",
        "connected_to_id IS NULL OR connected_to_id <> id",
    )
    # Typliste muss zu nexora.services.assets.NOT_A_HOST passen
    op.execute(
        """
        UPDATE asset AS a
           SET connected_to_id = a.parent_id,
               parent_id = CASE
                   WHEN gp.id IS NOT NULL
                        AND gp.asset_type::text NOT IN ('router', 'firewall', 'switch',
                            'access_point', 'printer', 'iot', 'client')
                        AND gp.id <> a.id
                   THEN gp.id END,
               locked_fields = CASE
                   WHEN 'parent_id' = ANY(a.locked_fields)
                   THEN array_append(array_remove(a.locked_fields, 'parent_id'),
                                     'connected_to_id')
                   ELSE a.locked_fields END
          FROM asset AS p
          LEFT JOIN asset AS gp ON gp.id = p.parent_id
         WHERE a.parent_id = p.id
           AND p.asset_type::text IN ('router', 'firewall', 'switch', 'access_point',
                                       'printer', 'iot', 'client')
        """
    )


def downgrade() -> None:
    # Netzanbindung zurück in das eine übergeordnete Feld, wo es nur sie gibt
    op.execute(
        "UPDATE asset SET parent_id = connected_to_id "
        "WHERE connected_to_id IS NOT NULL AND parent_id IS NULL"
    )
    op.drop_constraint(op.f("ck_asset_not_own_connection"), "asset", type_="check")
    op.drop_index("ix_asset_connected_to_id", table_name="asset")
    op.drop_constraint(op.f("fk_asset_connected_to_id_asset"), "asset", type_="foreignkey")
    op.drop_column("asset", "connected_to_id")
