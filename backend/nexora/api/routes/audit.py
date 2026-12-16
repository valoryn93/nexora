"""Audit-Log lesen (nur Administratoren)."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Query
from sqlalchemy import select

from nexora.api.deps import AdminPrincipal, Db
from nexora.api.schemas import AuditEventOut, AuditPage, AuditQuery
from nexora.db.models import AuditEvent

router = APIRouter(prefix="/audit", tags=["audit"])


@router.get("", response_model=AuditPage)
async def list_audit(_: AdminPrincipal, db: Db, query: Annotated[AuditQuery, Query()]) -> AuditPage:
    stmt = select(AuditEvent).order_by(AuditEvent.id.desc()).limit(query.limit + 1)
    if query.before_id is not None:
        stmt = stmt.where(AuditEvent.id < query.before_id)
    if query.action is not None:
        stmt = stmt.where(AuditEvent.action == query.action)
    if query.user_id is not None:
        stmt = stmt.where(AuditEvent.user_id == query.user_id)
    events = list((await db.execute(stmt)).scalars())
    has_more = len(events) > query.limit
    events = events[: query.limit]
    return AuditPage(
        items=[AuditEventOut.of(e) for e in events],
        next_cursor=events[-1].id if has_more and events else None,
    )
