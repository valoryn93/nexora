"""Jobs: Liste, Details mit Protokoll, manueller Start, Abbruch, Wiederholung."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, Query, Response, status
from sqlalchemy import ColumnElement, and_, delete, func, or_, select

from nexora.api.deps import AdminPrincipal, Client, Db, UserPrincipal
from nexora.api.schemas_inventory import (
    DeletedOut,
    JobCreateIn,
    JobDetailOut,
    JobKindOut,
    JobLogOut,
    JobOut,
    JobPage,
)
from nexora.core.errors import ConflictError, ValidationFailed
from nexora.db.models import Job, JobStatus
from nexora.db.models.jobs import ACTIVE_STATUSES
from nexora.jobs import queue, registry
from nexora.services import audit

router = APIRouter(prefix="/jobs", tags=["jobs"])

_RETRYABLE = (JobStatus.FAILED, JobStatus.INTERRUPTED, JobStatus.CANCELLED)
_FAILED = (JobStatus.FAILED, JobStatus.INTERRUPTED)
_RECENT = timedelta(days=1)
_RECENT_LIMIT = 20


def job_out(job: Job) -> JobOut:
    spec = registry.get(job.kind)
    return JobOut.of(job, spec.label if spec else job.kind)


def _cursor(job: Job) -> str:
    return f"{job.created_at.isoformat()}|{job.id}"


def _parse_cursor(cursor: str) -> tuple[datetime, uuid.UUID]:
    try:
        created, job_id = cursor.rsplit("|", 1)
        return datetime.fromisoformat(created), uuid.UUID(job_id)
    except ValueError:
        raise ValidationFailed("Ungültiger Cursor.") from None


@router.get("/kinds", response_model=list[JobKindOut])
async def job_kinds(_: UserPrincipal) -> list[JobKindOut]:
    return [
        JobKindOut(kind=s.kind, label=s.label, idempotent=s.idempotent, manual=s.manual)
        for s in registry.all_specs()
    ]


def _recent_failures() -> ColumnElement[bool]:
    return and_(Job.status.in_(_FAILED), Job.finished_at > func.now() - _RECENT)


@router.get("/recent-failures", response_model=list[JobOut])
async def recent_failures(_: UserPrincipal, db: Db) -> list[JobOut]:
    """Fehlgeschlagene und unterbrochene Jobs der letzten 24 Stunden (für die Übersicht)."""
    rows = (
        await db.execute(
            select(Job)
            .where(_recent_failures())
            .order_by(Job.finished_at.desc(), Job.id.desc())
            .limit(_RECENT_LIMIT)
        )
    ).scalars()
    return [job_out(j) for j in rows]


@router.post("/recent-failures/clear", response_model=DeletedOut)
async def clear_recent_failures(principal: AdminPrincipal, db: Db, client: Client) -> DeletedOut:
    """Löscht alle Meldungen aus „recent-failures“ samt Protokoll."""
    found = await db.execute(select(Job.id).where(_recent_failures()).with_for_update())
    ids = list(found.scalars())
    if ids:
        await db.execute(delete(Job).where(Job.id.in_(ids)))
        await audit.record(
            db,
            "job.cleared",
            actor=principal.user,
            object_type="job",
            ip=client.ip,
            details={"count": len(ids)},
        )
    return DeletedOut(deleted=len(ids))


@router.get("", response_model=JobPage)
async def list_jobs(
    _: UserPrincipal,
    db: Db,
    status_filter: Annotated[JobStatus | None, Query(alias="status")] = None,
    kind: Annotated[str | None, Query(max_length=80)] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    cursor: Annotated[str | None, Query(max_length=200)] = None,
) -> JobPage:
    stmt = select(Job)
    if status_filter:
        stmt = stmt.where(Job.status == status_filter)
    if kind:
        stmt = stmt.where(Job.kind == kind)
    if cursor:
        created, job_id = _parse_cursor(cursor)
        stmt = stmt.where(
            or_(Job.created_at < created, and_(Job.created_at == created, Job.id < job_id))
        )
    rows = list(
        (
            await db.execute(stmt.order_by(Job.created_at.desc(), Job.id.desc()).limit(limit + 1))
        ).scalars()
    )
    next_cursor = _cursor(rows[limit - 1]) if len(rows) > limit else None
    return JobPage(items=[job_out(j) for j in rows[:limit]], next_cursor=next_cursor)


@router.post("", response_model=JobOut, status_code=status.HTTP_201_CREATED)
async def create_job(
    body: JobCreateIn, principal: AdminPrincipal, db: Db, client: Client
) -> JobOut:
    spec = registry.get(body.kind)
    if spec is None or not spec.manual:
        raise ValidationFailed("Diese Job-Art kann nicht von Hand gestartet werden.")
    job = await queue.enqueue(
        db,
        body.kind,
        body.payload,
        created_by=principal.user.id,
        dedupe_key=f"manual:{body.kind}",
    )
    if job is None:
        raise ConflictError("Ein Job dieser Art wartet bereits oder läuft gerade.")
    await audit.record(
        db,
        "job.started",
        actor=principal.user,
        object_type="job",
        object_id=job.id,
        ip=client.ip,
        details={"kind": body.kind},
    )
    return job_out(job)


@router.get("/{job_id}", response_model=JobDetailOut)
async def get_job(
    job_id: uuid.UUID,
    _: UserPrincipal,
    db: Db,
    after_log_id: Annotated[int, Query(ge=0)] = 0,
) -> JobDetailOut:
    job = await queue.get_job(db, job_id)
    entries = await queue.logs(db, job.id, after_id=after_log_id)
    return JobDetailOut(job=job_out(job), logs=[JobLogOut.of(e) for e in entries])


@router.post("/{job_id}/cancel", response_model=JobOut)
async def cancel_job(
    job_id: uuid.UUID, principal: AdminPrincipal, db: Db, client: Client
) -> JobOut:
    job = await queue.request_cancel(db, await queue.get_job(db, job_id))
    await audit.record(
        db,
        "job.cancelled",
        actor=principal.user,
        object_type="job",
        object_id=job.id,
        ip=client.ip,
        details={"kind": job.kind},
    )
    return job_out(job)


@router.delete("/{job_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_job(
    job_id: uuid.UUID, principal: AdminPrincipal, db: Db, client: Client
) -> Response:
    """Löscht einen beendeten Job samt Protokoll (laufende und wartende nicht)."""
    job = await queue.get_job(db, job_id)
    if job.status in ACTIVE_STATUSES:
        raise ConflictError("Wartende und laufende Jobs lassen sich nicht löschen.")
    await audit.record(
        db,
        "job.deleted",
        actor=principal.user,
        object_type="job",
        object_id=job.id,
        ip=client.ip,
        details={"kind": job.kind, "status": job.status.value},
    )
    await db.delete(job)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/{job_id}/retry", response_model=JobOut, status_code=status.HTTP_201_CREATED)
async def retry_job(job_id: uuid.UUID, principal: AdminPrincipal, db: Db, client: Client) -> JobOut:
    """Startet einen beendeten Job als neuen Job mit denselben Parametern."""
    original = await queue.get_job(db, job_id)
    if original.status not in _RETRYABLE:
        raise ConflictError("Nur fehlgeschlagene, unterbrochene oder abgebrochene Jobs.")
    job = await queue.enqueue(
        db,
        original.kind,
        original.payload,
        created_by=principal.user.id,
        dedupe_key=original.dedupe_key,
    )
    if job is None:
        raise ConflictError("Ein Job dieser Art wartet bereits oder läuft gerade.")
    await audit.record(
        db,
        "job.retried",
        actor=principal.user,
        object_type="job",
        object_id=job.id,
        ip=client.ip,
        details={"kind": job.kind, "original": str(original.id)},
    )
    return job_out(job)
