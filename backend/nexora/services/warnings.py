"""Hinweise für die Übersicht: Dinge, die im Homelab Aufmerksamkeit brauchen."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from nexora.core import clock
from nexora.db.models import Asset, AssetFact, AssetStatus, AssetType

BACKUP_MAX_AGE = timedelta(days=7)
_GUESTS = (AssetType.LXC, AssetType.VM)


@dataclass(frozen=True)
class Warning:
    code: str
    severity: str  # "critical" oder "warning"
    message: str
    asset_id: uuid.UUID | None = None
    asset_name: str | None = None
    record_id: uuid.UUID | None = None


def _int(value: Any) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) else 0


def _when(value: Any) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.tzinfo else None


async def collect(db: AsyncSession) -> list[Warning]:
    assets = {
        a.id: a
        for a in (
            await db.execute(select(Asset).where(Asset.status != AssetStatus.RETIRED))
        ).scalars()
    }
    facts: dict[uuid.UUID, dict[str, Any]] = {}
    keys = ("system.failed_services", "system.security_updates", "backup")
    for fact in (await db.execute(select(AssetFact).where(AssetFact.key.in_(keys)))).scalars():
        facts.setdefault(fact.asset_id, {})[fact.key] = fact.value
    now = clock.utcnow()
    result: list[Warning] = []

    for asset in sorted(assets.values(), key=lambda a: a.name.lower()):
        parent = assets.get(asset.parent_id) if asset.parent_id else None
        if asset.asset_type == AssetType.PBS and parent and parent.asset_type == AssetType.PVE_NODE:
            result.append(
                Warning(
                    "pbs_same_host",
                    "critical",
                    f"Der Backup-Server läuft auf {parent.name} – fällt der Host aus, "
                    "sind die Sicherungen seiner Gäste ebenfalls nicht erreichbar.",
                    asset.id,
                    asset.name,
                )
            )
        own = facts.get(asset.id, {})
        failed = _int(own.get("system.failed_services"))
        if failed:
            result.append(
                Warning(
                    "failed_services",
                    "warning",
                    f"{failed} systemd-Dienst(e) im Zustand „failed“.",
                    asset.id,
                    asset.name,
                )
            )
        security = _int(own.get("system.security_updates"))
        if security:
            result.append(
                Warning(
                    "security_updates",
                    "warning",
                    f"{security} Sicherheitsupdate(s) verfügbar.",
                    asset.id,
                    asset.name,
                )
            )
        backup = own.get("backup")
        if (
            asset.asset_type in _GUESTS
            and asset.status == AssetStatus.ACTIVE
            and isinstance(backup, dict)
        ):
            last = _when(backup.get("last_at"))
            if _int(backup.get("count")) == 0 or last is None:
                result.append(
                    Warning(
                        "backup_missing",
                        "critical",
                        "Keine Sicherung im PBS gefunden.",
                        asset.id,
                        asset.name,
                    )
                )
            elif now - last > BACKUP_MAX_AGE:
                result.append(
                    Warning(
                        "backup_old",
                        "warning",
                        f"Letzte Sicherung vom {last:%d.%m.%Y} ist älter als "
                        f"{BACKUP_MAX_AGE.days} Tage.",
                        asset.id,
                        asset.name,
                    )
                )
            if backup.get("verify") == "failed":
                result.append(
                    Warning(
                        "backup_verify_failed",
                        "critical",
                        "Die Prüfung (Verify) der letzten Sicherung ist fehlgeschlagen.",
                        asset.id,
                        asset.name,
                    )
                )
    from nexora.services.knowledge import expiries

    for item in await expiries(db):
        when = f"{item.due:%d.%m.%Y}"
        result.append(
            Warning(
                "expiry_overdue" if item.overdue else "expiry_soon",
                "critical" if item.overdue else "warning",
                f"{item.template} „{item.title}“: {item.field} "
                + (f"war am {when} fällig." if item.overdue else f"am {when}."),
                record_id=item.record_id,
            )
        )
    order = {"critical": 0, "warning": 1}
    return sorted(result, key=lambda w: order.get(w.severity, 2))
