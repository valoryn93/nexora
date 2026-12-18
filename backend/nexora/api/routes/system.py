"""Systeminformationen: Status der Job-Engine (Admins) und Kennzahlen (alle)."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from fastapi import APIRouter, Request
from sqlalchemy import func, select, true

from nexora import __version__
from nexora.api.deps import AdminPrincipal, Db, UserPrincipal
from nexora.api.schemas_inventory import (
    InventorySummaryOut,
    ScheduleOut,
    SystemStatusOut,
    WorkerOut,
)
from nexora.core import clock
from nexora.db.models import (
    Asset,
    AssetStatus,
    CandidateStatus,
    DiscoveryCandidate,
    DiscoverySource,
    Job,
    JobSchedule,
    JobStatus,
    Network,
    NetworkClient,
    Report,
)
from nexora.jobs import registry
from nexora.jobs.worker import oldest_queued_age_seconds, worker_status_query
from nexora.services import assets
from nexora.update import state as update_state
from nexora.update.github import is_newer

router = APIRouter(prefix="/system", tags=["system"])


def _stale_after(request: Request) -> timedelta:
    # Ein Worker gilt als offline, wenn er drei Herzschläge verpasst hat.
    return timedelta(seconds=request.app.state.settings.jobs.heartbeat_seconds * 3)


async def _failed_last_day(db: Db) -> int:
    return int(
        (
            await db.execute(
                select(func.count())
                .select_from(Job)
                .where(
                    Job.status.in_([JobStatus.FAILED, JobStatus.INTERRUPTED]),
                    Job.finished_at > func.now() - timedelta(days=1),
                )
            )
        ).scalar_one()
    )


@router.get("/openapi.json", include_in_schema=False)
async def openapi(request: Request, _: AdminPrincipal) -> dict[str, Any]:
    """API-Beschreibung (OpenAPI 3); in Produktion nur für Administratoren abrufbar."""
    schema: dict[str, Any] = request.app.openapi()
    return schema


@router.get("/version")
async def version(_: AdminPrincipal) -> dict[str, str]:
    return {"version": __version__}


@router.get("/status", response_model=SystemStatusOut)
async def system_status(request: Request, _: AdminPrincipal, db: Db) -> SystemStatusOut:
    workers = list((await db.execute(worker_status_query(_stale_after(request)))).scalars())
    counts = dict(
        (
            await db.execute(
                select(Job.status, func.count())
                .where(Job.status.in_([JobStatus.QUEUED, JobStatus.RUNNING]))
                .group_by(Job.status)
            )
        )
        .tuples()
        .all()
    )
    schedules = list((await db.execute(select(JobSchedule).order_by(JobSchedule.name))).scalars())
    source_names = {
        f"discovery:{source_id}": name
        for source_id, name in (
            await db.execute(select(DiscoverySource.id, DiscoverySource.name))
        ).all()
    }
    return SystemStatusOut(
        version=__version__,
        workers=[WorkerOut.model_validate(w, from_attributes=True) for w in workers],
        queued_jobs=int(counts.get(JobStatus.QUEUED, 0)),
        running_jobs=int(counts.get(JobStatus.RUNNING, 0)),
        oldest_queued_seconds=await oldest_queued_age_seconds(db),
        failed_jobs_24h=await _failed_last_day(db),
        schedules=[
            ScheduleOut(
                name=s.name,
                kind=s.kind,
                label=(
                    f"Discovery: {source_names[s.name]}"
                    if s.name in source_names
                    else (spec.label if (spec := registry.get(s.kind)) else s.kind)
                ),
                interval_seconds=s.interval_seconds,
                enabled=s.enabled,
                last_enqueued_at=s.last_enqueued_at,
            )
            for s in schedules
        ],
    )


async def _update_available(db: Db) -> str | None:
    """Neuere Version aus der letzten Prüfung (für den Hinweis in der Übersicht)."""
    release = (await update_state.latest(db)).get("release")
    if isinstance(release, dict):
        version = str(release.get("version") or "")
        if is_newer(version, __version__):
            return version
    return None


@router.get("/summary", response_model=InventorySummaryOut)
async def summary(request: Request, _: UserPrincipal, db: Db) -> InventorySummaryOut:
    workers = list((await db.execute(worker_status_query(_stale_after(request)))).scalars())
    networks = int((await db.execute(select(func.count()).select_from(Network))).scalar_one())
    return InventorySummaryOut(
        assets_by_type=await assets.counts_by_type(db),
        os_counts=await assets.os_counts(db),
        update_available=await _update_available(db),
        health_counts=await assets.health_counts(db, clock.utcnow()),
        sources=await _count(db, DiscoverySource, true()),
        reports=await _count(db, Report, true()),
        networks=networks,
        workers_online=len(workers),
        failed_jobs_24h=await _failed_last_day(db),
        missing_assets=await _count(db, Asset, Asset.status == AssetStatus.MISSING),
        pending_candidates=await _count(
            db, DiscoveryCandidate, DiscoveryCandidate.status == CandidateStatus.PENDING
        ),
        failed_sources=await _count(
            db,
            DiscoverySource,
            DiscoverySource.enabled.is_(True) & (DiscoverySource.last_status == "failed"),
        ),
        unknown_clients=await _count(
            db,
            NetworkClient,
            NetworkClient.asset_id.is_(None) & NetworkClient.ignored.is_(False),
        ),
    )


async def _count(db: Db, model: Any, condition: Any) -> int:
    return int(
        (await db.execute(select(func.count()).select_from(model).where(condition))).scalar_one()
    )
