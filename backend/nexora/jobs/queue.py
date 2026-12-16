"""Einreihen, Abbrechen und Abfragen von Jobs."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from pydantic import ValidationError
from sqlalchemy import func, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from nexora.core.errors import ConflictError, NotFoundError, ValidationFailed
from nexora.db.models import Job, JobLog, JobStatus
from nexora.jobs import registry


async def enqueue(
    db: AsyncSession,
    kind: str,
    payload: dict[str, Any] | None = None,
    *,
    created_by: uuid.UUID | None = None,
    dedupe_key: str | None = None,
    run_after: datetime | None = None,
    priority: int = 0,
) -> Job | None:
    """Legt einen Job an. Gibt ``None`` zurück, wenn mit gleichem ``dedupe_key``
    bereits ein Job wartet oder läuft."""
    spec = registry.get(kind)
    if spec is None:
        raise ValidationFailed(f"Unbekannte Job-Art: {kind}")
    try:
        validated = spec.payload_model.model_validate(payload or {})
    except ValidationError as exc:
        raise ValidationFailed(
            f"Ungültige Parameter für {kind}: {exc.error_count()} Fehler"
        ) from None

    values: dict[str, Any] = {
        "kind": kind,
        "payload": validated.model_dump(mode="json"),
        "idempotent": spec.idempotent,
        "max_attempts": spec.max_attempts,
        "priority": priority,
        "dedupe_key": dedupe_key,
        "created_by": created_by,
    }
    if run_after is not None:
        values["run_after"] = run_after
    stmt = insert(Job).values(**values)
    if dedupe_key is not None:
        stmt = stmt.on_conflict_do_nothing(
            index_elements=[Job.dedupe_key],
            # Als fester Text: Mit gebundenen Parametern findet PostgreSQL den partiellen
            # Index nicht mehr, sobald es für die vorbereitete Anweisung einen generischen
            # Plan verwendet (ab der sechsten Ausführung auf derselben Verbindung).
            index_where=text("status IN ('queued', 'running') AND dedupe_key IS NOT NULL"),
        )
    job_id = (await db.execute(stmt.returning(Job.id))).scalar_one_or_none()
    if job_id is None:
        return None
    job = await db.get(Job, job_id)
    if job is None:  # pragma: no cover - gerade eingefügt, kann nicht fehlen
        raise RuntimeError("Eingefügter Job nicht gefunden")
    return job


async def get_job(db: AsyncSession, job_id: uuid.UUID) -> Job:
    job = await db.get(Job, job_id)
    if job is None:
        raise NotFoundError("Job nicht gefunden.")
    return job


async def request_cancel(db: AsyncSession, job: Job) -> Job:
    """Wartende Jobs werden sofort abgebrochen, laufende beim nächsten Prüfpunkt."""
    if job.status == JobStatus.QUEUED:
        job.status = JobStatus.CANCELLED
        job.finished_at = func.now()
        db.add(JobLog(job_id=job.id, level="warning", message="Abgebrochen, bevor er startete."))
    elif job.status == JobStatus.RUNNING:
        job.cancel_requested = True
        db.add(JobLog(job_id=job.id, level="warning", message="Abbruch angefordert."))
    else:
        raise ConflictError("Der Job ist bereits beendet.")
    await db.flush()
    await db.refresh(job)
    return job


async def logs(
    db: AsyncSession, job_id: uuid.UUID, *, after_id: int = 0, limit: int = 500
) -> list[JobLog]:
    result = await db.execute(
        select(JobLog)
        .where(JobLog.job_id == job_id, JobLog.id > after_id)
        .order_by(JobLog.id)
        .limit(limit)
    )
    return list(result.scalars())
