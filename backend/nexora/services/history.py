"""Bestandshistorie (change_event) und Hilfen zum Vergleichen von Feldern."""

from __future__ import annotations

import enum
import ipaddress
import uuid
from datetime import datetime
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from nexora.db.models import ChangeEvent, RecordSource, User


def jsonable(value: Any) -> Any:
    """Werte für die JSON-Historie aufbereiten (UUID, Enum, Datum, Netzadressen)."""
    if isinstance(value, enum.Enum):
        return value.value
    if isinstance(value, uuid.UUID | datetime):
        return str(value)
    if isinstance(
        value,
        ipaddress.IPv4Network
        | ipaddress.IPv6Network
        | ipaddress.IPv4Interface
        | ipaddress.IPv6Interface
        | ipaddress.IPv4Address
        | ipaddress.IPv6Address,
    ):
        return str(value)
    if isinstance(value, list | tuple):
        return [jsonable(v) for v in value]
    return value


def apply_changes(obj: Any, changes: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Setzt Attribute und liefert nur die tatsächlich geänderten Felder (alt/neu)."""
    diff: dict[str, dict[str, Any]] = {}
    for field, new in changes.items():
        old = getattr(obj, field)
        if jsonable(old) != jsonable(new):
            diff[field] = {"old": jsonable(old), "new": jsonable(new)}
            setattr(obj, field, new)
    return diff


async def record(
    db: AsyncSession,
    *,
    object_type: str,
    object_id: uuid.UUID | str,
    action: str,
    changes: dict[str, Any],
    actor: User | None,
    asset_id: uuid.UUID | None = None,
    source: RecordSource = RecordSource.MANUAL,
) -> None:
    db.add(
        ChangeEvent(
            object_type=object_type,
            object_id=str(object_id),
            asset_id=asset_id,
            action=action,
            changes=changes,
            source=source,
            user_id=actor.id if actor else None,
            username=actor.username if actor else None,
        )
    )
