"""Schreiben ins Audit-Log. Einträge enthalten nie Geheimnisse."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from nexora.core.logging import redact_value
from nexora.db.models import AuditEvent, User


async def record(
    db: AsyncSession,
    action: str,
    *,
    actor: User | None = None,
    actor_username: str | None = None,
    object_type: str | None = None,
    object_id: str | uuid.UUID | None = None,
    ip: str | None = None,
    details: dict[str, Any] | None = None,
) -> None:
    """Fügt einen Audit-Eintrag in die laufende Transaktion ein.

    Der Eintrag wird mit derselben Transaktion festgeschrieben wie die Änderung,
    die er beschreibt; schlägt die Änderung fehl, entsteht auch kein Eintrag.
    """
    safe_details = {k: redact_value(k, v) for k, v in (details or {}).items()}
    db.add(
        AuditEvent(
            user_id=actor.id if actor else None,
            username=(actor.username if actor else actor_username),
            action=action,
            object_type=object_type,
            object_id=str(object_id) if object_id is not None else None,
            ip=ip,
            details=safe_details,
        )
    )
