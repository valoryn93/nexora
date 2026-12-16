"""Eingebaute Wartungsjobs."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from sqlalchemy import delete, or_

from nexora.core import clock
from nexora.db.models import AuthSession, Job, JobStatus
from nexora.jobs.context import JobContext
from nexora.jobs.registry import JobSpec, register

_FINISHED = (JobStatus.SUCCEEDED, JobStatus.FAILED, JobStatus.CANCELLED, JobStatus.INTERRUPTED)


async def purge_sessions(ctx: JobContext) -> dict[str, Any]:
    security = ctx.settings.security
    now = clock.utcnow()
    idle_cutoff = now - timedelta(minutes=security.session_idle_minutes)
    async with ctx.session_factory() as db:
        result = await db.execute(
            delete(AuthSession).where(
                or_(
                    AuthSession.expires_at <= now,
                    AuthSession.mfa_pending.is_(False) & (AuthSession.last_seen_at <= idle_cutoff),
                )
            )
        )
        await db.commit()
    removed = int(result.rowcount or 0)  # type: ignore[attr-defined]
    await ctx.log(f"{removed} abgelaufene Sitzungen entfernt.")
    return {"removed_sessions": removed}


async def purge_jobs(ctx: JobContext) -> dict[str, Any]:
    cutoff = clock.utcnow() - timedelta(days=ctx.settings.jobs.retention_days)
    async with ctx.session_factory() as db:
        result = await db.execute(
            delete(Job).where(
                Job.status.in_(_FINISHED),
                Job.finished_at.is_not(None),
                Job.finished_at < cutoff,
                Job.id != ctx.job_id,
            )
        )
        await db.commit()
    removed = int(result.rowcount or 0)  # type: ignore[attr-defined]
    await ctx.log(
        f"{removed} abgeschlossene Jobs älter als {ctx.settings.jobs.retention_days} Tage entfernt."
    )
    return {"removed_jobs": removed}


register(
    JobSpec(
        kind="maintenance.purge_sessions",
        label="Abgelaufene Sitzungen entfernen",
        handler=purge_sessions,
        idempotent=True,
        manual=True,
    )
)
register(
    JobSpec(
        kind="maintenance.purge_jobs",
        label="Alte Jobs entfernen",
        handler=purge_jobs,
        idempotent=True,
        manual=True,
    )
)
