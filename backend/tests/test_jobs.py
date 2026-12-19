from __future__ import annotations

import asyncio
import uuid
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select, text, update

from nexora.api.app import create_app
from nexora.core.config import Settings
from nexora.db.models import AuthSession, Job, JobSchedule, JobStatus, WorkerHeartbeat
from nexora.jobs import queue, registry
from nexora.jobs.context import JobContext
from nexora.jobs.registry import JobSpec
from nexora.jobs.worker import Worker, backoff_seconds
from tests.authhelpers import csrf, logged_in, make_user, reset_users

# ------------------------------------------------------------ Test-Job-Arten


class DemoPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    mode: str = "ok"
    seconds: float = 0.0


async def _handler(ctx: JobContext) -> dict[str, Any]:
    payload = ctx.payload
    assert isinstance(payload, DemoPayload)
    await ctx.log(f"Modus {payload.mode}, Versuch {ctx.attempt}")
    if payload.mode == "fail":
        raise RuntimeError("geplanter Fehler mit password=geheim")
    if payload.mode == "fail_once" and ctx.attempt == 1:
        raise RuntimeError("erster Versuch scheitert")
    if payload.mode == "wait_cancel":
        for _ in range(200):
            await ctx.check_cancelled()
            await asyncio.sleep(0.05)
    if payload.mode == "sleep":
        await asyncio.sleep(payload.seconds)
    await ctx.progress(50)
    return {"mode": payload.mode}


for _kind, _idem in (("test.idempotent", True), ("test.once", False)):
    if registry.get(_kind) is None:
        registry.register(
            JobSpec(
                kind=_kind,
                label=_kind,
                handler=_handler,
                idempotent=_idem,
                max_attempts=3,
                payload_model=DemoPayload,
            )
        )


# ------------------------------------------------------------------ Fixtures


@pytest.fixture
def job_settings(migrated_settings: Settings) -> Settings:
    jobs = migrated_settings.jobs.model_copy(
        update={
            "poll_interval_seconds": 0.1,
            "lease_seconds": 10,
            "heartbeat_seconds": 1,
            "reaper_interval_seconds": 1,
            "scheduler_interval_seconds": 1,
            "shutdown_grace_seconds": 1,
        }
    )
    return migrated_settings.model_copy(update={"jobs": jobs})


@pytest.fixture(autouse=True)
async def _clean(app: FastAPI) -> None:
    await reset_users(app)
    async with app.state.session_factory() as db:
        await db.execute(update(JobSchedule).values(last_enqueued_at=None, enabled=True))
        await db.commit()


@pytest.fixture
async def worker(job_settings: Settings, app: FastAPI) -> Any:
    w = Worker(job_settings, engine=app.state.engine, worker_id="test-worker")
    yield w
    w.request_stop()


async def _enqueue(app: FastAPI, kind: str, **payload: Any) -> uuid.UUID:
    async with app.state.session_factory() as db:
        job = await queue.enqueue(db, kind, payload)
        await db.commit()
        assert job is not None
        return job.id


async def _job(app: FastAPI, job_id: uuid.UUID) -> Job:
    async with app.state.session_factory() as db:
        job: Job | None = await db.get(Job, job_id)
        assert job is not None
        return job


async def _logs(app: FastAPI, job_id: uuid.UUID) -> list[str]:
    async with app.state.session_factory() as db:
        return [entry.message for entry in await queue.logs(db, job_id)]


# --------------------------------------------------------------------- Abläufe


async def test_success(app: FastAPI, worker: Worker) -> None:
    job_id = await _enqueue(app, "test.idempotent")
    assert await worker.run_once()
    job = await _job(app, job_id)
    assert job.status == JobStatus.SUCCEEDED
    assert job.result == {"mode": "ok"}
    assert job.progress == 100 and job.attempts == 1
    assert job.lease_until is None and job.finished_at is not None
    logs = await _logs(app, job_id)
    assert logs[0].startswith("Start (Versuch 1 von 3)")
    assert logs[-1] == "Erfolgreich abgeschlossen."
    assert not await worker.run_once()  # nichts mehr zu tun


async def test_idempotent_job_is_retried_with_backoff(app: FastAPI, worker: Worker) -> None:
    job_id = await _enqueue(app, "test.idempotent", mode="fail_once")
    await worker.run_once()
    job = await _job(app, job_id)
    assert job.status == JobStatus.QUEUED
    assert job.error and "erster Versuch" in job.error
    assert not await worker.run_once()  # Backoff: noch nicht fällig

    async with app.state.session_factory() as db:
        await db.execute(update(Job).where(Job.id == job_id).values(run_after=text("now()")))
        await db.commit()
    await worker.run_once()
    job = await _job(app, job_id)
    assert job.status == JobStatus.SUCCEEDED and job.attempts == 2


async def test_failures_exhaust_attempts(app: FastAPI, worker: Worker) -> None:
    job_id = await _enqueue(app, "test.idempotent", mode="fail")
    for _ in range(3):
        async with app.state.session_factory() as db:
            await db.execute(update(Job).where(Job.id == job_id).values(run_after=text("now()")))
            await db.commit()
        await worker.run_once()
    job = await _job(app, job_id)
    assert job.status == JobStatus.FAILED and job.attempts == 3
    assert job.error and "geheim" not in job.error  # Redaktion
    assert not any("geheim" in line for line in await _logs(app, job_id))


async def test_non_idempotent_failure_is_final(app: FastAPI, worker: Worker) -> None:
    job_id = await _enqueue(app, "test.once", mode="fail")
    await worker.run_once()
    assert (await _job(app, job_id)).status == JobStatus.FAILED


def test_backoff() -> None:
    assert [backoff_seconds(n) for n in (1, 2, 3)] == [30, 60, 120]
    assert backoff_seconds(30) == 3600


async def test_unknown_kind_fails(app: FastAPI, worker: Worker) -> None:
    async with app.state.session_factory() as db:
        job = Job(kind="gibt.es.nicht", idempotent=True, payload={})
        db.add(job)
        await db.commit()
    await worker.run_once()
    assert (await _job(app, job.id)).status == JobStatus.FAILED


async def test_cancel_queued_and_running(app: FastAPI, worker: Worker) -> None:
    queued = await _enqueue(app, "test.idempotent")
    async with app.state.session_factory() as db:
        await queue.request_cancel(db, await queue.get_job(db, queued))
        await db.commit()
    assert (await _job(app, queued)).status == JobStatus.CANCELLED

    running = await _enqueue(app, "test.once", mode="wait_cancel")
    task = asyncio.create_task(worker.run_once())
    for _ in range(50):
        if (await _job(app, running)).status == JobStatus.RUNNING:
            break
        await asyncio.sleep(0.05)
    async with app.state.session_factory() as db:
        await queue.request_cancel(db, await queue.get_job(db, running))
        await db.commit()
    await task
    assert (await _job(app, running)).status == JobStatus.CANCELLED


async def test_dedupe_key(app: FastAPI) -> None:
    async with app.state.session_factory() as db:
        first = await queue.enqueue(db, "test.idempotent", dedupe_key="einmalig")
        second = await queue.enqueue(db, "test.idempotent", dedupe_key="einmalig")
        await db.commit()
    assert first is not None and second is None


async def test_invalid_payload_rejected(app: FastAPI) -> None:
    from nexora.core.errors import ValidationFailed

    async with app.state.session_factory() as db:
        with pytest.raises(ValidationFailed):
            await queue.enqueue(db, "test.idempotent", {"unbekannt": 1})
        with pytest.raises(ValidationFailed):
            await queue.enqueue(db, "gibt.es.nicht")


# -------------------------------------------------- Ausfall und Wiederaufnahme


async def _simulate_crash(app: FastAPI, job_id: uuid.UUID) -> None:
    """Job als 'läuft' auf einem verschwundenen Worker mit abgelaufener Lease markieren."""
    async with app.state.session_factory() as db:
        await db.execute(
            update(Job)
            .where(Job.id == job_id)
            .values(
                status=JobStatus.RUNNING,
                worker_id="verschwunden",
                attempts=1,
                lease_until=text("now() - interval '1 minute'"),
            )
        )
        await db.commit()


async def test_reaper_requeues_idempotent_job(app: FastAPI, worker: Worker) -> None:
    job_id = await _enqueue(app, "test.idempotent")
    await _simulate_crash(app, job_id)
    assert await worker.reap() == 1
    assert (await _job(app, job_id)).status == JobStatus.QUEUED
    await worker.run_once()
    job = await _job(app, job_id)
    assert job.status == JobStatus.SUCCEEDED and job.attempts == 2


async def test_reaper_interrupts_non_idempotent_job(app: FastAPI, worker: Worker) -> None:
    job_id = await _enqueue(app, "test.once")
    await _simulate_crash(app, job_id)
    await worker.reap()
    job = await _job(app, job_id)
    assert job.status == JobStatus.INTERRUPTED
    assert any("nicht automatisch wiederholt" in line for line in await _logs(app, job_id))
    assert not await worker.run_once()


async def test_live_lease_is_not_reaped(app: FastAPI, worker: Worker) -> None:
    job_id = await _enqueue(app, "test.once")
    async with app.state.session_factory() as db:
        await db.execute(
            update(Job)
            .where(Job.id == job_id)
            .values(
                status=JobStatus.RUNNING,
                worker_id="anderer",
                lease_until=text("now() + interval '1 minute'"),
            )
        )
        await db.commit()
    assert await worker.reap() == 0


async def test_two_workers_never_claim_same_job(app: FastAPI, job_settings: Settings) -> None:
    ids = [await _enqueue(app, "test.idempotent", mode="sleep", seconds=0.2) for _ in range(6)]
    workers = [Worker(job_settings, engine=app.state.engine, worker_id=f"w{i}") for i in range(3)]
    claimed = await asyncio.gather(*(w.claim() for w in workers for _ in range(2)))
    claimed_ids = [j.id for j in claimed if j is not None]
    assert len(claimed_ids) == 6 and len(set(claimed_ids)) == 6
    assert set(claimed_ids) == set(ids)


async def test_lease_loss_stops_job(app: FastAPI, job_settings: Settings) -> None:
    w = Worker(job_settings, engine=app.state.engine, worker_id="verlierer")
    job_id = await _enqueue(app, "test.once", mode="sleep", seconds=10)
    job = await w.claim()
    assert job is not None
    # Ein anderer Prozess übernimmt den Job (z. B. nach Reaper-Lauf).
    async with app.state.session_factory() as db:
        await db.execute(update(Job).where(Job.id == job_id).values(worker_id="neuer-besitzer"))
        await db.commit()
    w.jobs = w.jobs.model_copy(update={"lease_seconds": 3})  # Lease-Prüfung jede Sekunde
    await asyncio.wait_for(w.execute(job), timeout=5)
    assert (await _job(app, job_id)).worker_id == "neuer-besitzer"
    assert (await _job(app, job_id)).status == JobStatus.RUNNING  # unverändert


# ------------------------------------------------------- Worker und Scheduler


async def test_worker_loop_scheduler_and_heartbeat(app: FastAPI, worker: Worker) -> None:
    task = asyncio.create_task(worker.run())
    try:
        for _ in range(100):
            async with app.state.session_factory() as db:
                done = (
                    (
                        await db.execute(
                            select(Job).where(
                                Job.kind == "maintenance.purge_sessions",
                                Job.status == JobStatus.SUCCEEDED,
                            )
                        )
                    )
                    .scalars()
                    .first()
                )
                beat = await db.get(WorkerHeartbeat, "test-worker")
            if done is not None and beat is not None:
                break
            await asyncio.sleep(0.1)
        assert done is not None, "Zeitplan hat keinen Job angelegt"
        assert beat is not None
        # Zweiter Scheduler-Lauf legt innerhalb des Intervalls nichts neu an.
        assert await worker.schedule() == 0
    finally:
        worker.request_stop()
        await asyncio.wait_for(task, timeout=5)
    async with app.state.session_factory() as db:
        assert await db.get(WorkerHeartbeat, "test-worker") is None


async def test_shutdown_interrupts_running_job(app: FastAPI, worker: Worker) -> None:
    job_id = await _enqueue(app, "test.once", mode="sleep", seconds=30)
    task = asyncio.create_task(worker.run())
    for _ in range(100):
        if (await _job(app, job_id)).status == JobStatus.RUNNING:
            break
        await asyncio.sleep(0.05)
    worker.request_stop()
    await asyncio.wait_for(task, timeout=10)
    job = await _job(app, job_id)
    assert job.status == JobStatus.INTERRUPTED


async def test_purge_jobs_and_sessions(app: FastAPI, worker: Worker) -> None:
    user_id = await make_user(app, "anna")
    async with app.state.session_factory() as db:
        old = Job(
            kind="test.idempotent",
            idempotent=True,
            status=JobStatus.SUCCEEDED,
            finished_at=text("now() - interval '400 days'"),
        )
        recent = Job(
            kind="test.idempotent",
            idempotent=True,
            status=JobStatus.SUCCEEDED,
            finished_at=text("now()"),
        )
        expired = AuthSession(
            token_hash=b"x" * 32,
            csrf_hash=b"y" * 32,
            user_id=user_id,
            expires_at=text("now() - interval '1 hour'"),
        )
        db.add_all([old, recent, expired])
        await db.commit()
    await _enqueue(app, "maintenance.purge_jobs")
    await _enqueue(app, "maintenance.purge_sessions")
    await worker.run_once()
    await worker.run_once()
    async with app.state.session_factory() as db:
        assert await db.get(Job, old.id) is None
        assert await db.get(Job, recent.id) is not None
        assert (await db.execute(select(AuthSession))).first() is None


# ------------------------------------------------------------------------ API


async def test_job_survives_api_restart(job_settings: Settings, app: FastAPI) -> None:
    """Abnahmekriterium Phase 3: Ein Job läuft weiter, wenn die API neu startet."""
    await make_user(app, "admin")
    first_api = create_app(job_settings)
    async with (
        first_api.router.lifespan_context(first_api),
        AsyncClient(transport=ASGITransport(app=first_api), base_url="https://testserver") as c,
    ):
        await logged_in(c, "admin")
        created = await c.post(
            "/api/v1/jobs", json={"kind": "maintenance.purge_jobs"}, headers=csrf(c)
        )
        assert created.status_code == 201
        job_id = uuid.UUID(created.json()["id"])
    # API ist beendet; der Worker arbeitet unabhängig weiter.
    w = Worker(job_settings, worker_id="unabhaengig")
    try:
        assert await w.run_once()
    finally:
        await w.engine.dispose()
    second_api = create_app(job_settings)
    async with (
        second_api.router.lifespan_context(second_api),
        AsyncClient(transport=ASGITransport(app=second_api), base_url="https://testserver") as c,
    ):
        await logged_in(c, "admin")
        detail = (await c.get(f"/api/v1/jobs/{job_id}")).json()
    assert detail["job"]["status"] == "succeeded"
    assert detail["logs"][-1]["message"] == "Erfolgreich abgeschlossen."


async def test_job_api(app: FastAPI, client: AsyncClient, worker: Worker) -> None:
    await make_user(app, "admin")
    await logged_in(client, "admin")
    kinds = (await client.get("/api/v1/jobs/kinds")).json()
    assert {
        "kind": "maintenance.purge_jobs",
        "label": "Alte Jobs entfernen",
        "idempotent": True,
        "manual": True,
    } in kinds

    not_manual = await client.post("/api/v1/jobs", json={"kind": "test.once"}, headers=csrf(client))
    assert not_manual.status_code == 422
    created = await client.post(
        "/api/v1/jobs", json={"kind": "maintenance.purge_sessions"}, headers=csrf(client)
    )
    job_id = created.json()["id"]
    twice = await client.post(
        "/api/v1/jobs", json={"kind": "maintenance.purge_sessions"}, headers=csrf(client)
    )
    assert twice.status_code == 409

    listing = (await client.get("/api/v1/jobs", params={"status": "queued"})).json()
    assert [j["id"] for j in listing["items"]] == [job_id]
    cancelled = await client.post(f"/api/v1/jobs/{job_id}/cancel", headers=csrf(client))
    assert cancelled.json()["status"] == "cancelled"
    again = await client.post(f"/api/v1/jobs/{job_id}/cancel", headers=csrf(client))
    assert again.status_code == 409

    retried = await client.post(f"/api/v1/jobs/{job_id}/retry", headers=csrf(client))
    assert retried.status_code == 201
    await worker.run_once()
    detail = (await client.get(f"/api/v1/jobs/{retried.json()['id']}")).json()
    assert detail["job"]["status"] == "succeeded"
    first_log = detail["logs"][0]["id"]
    tail = (
        await client.get(f"/api/v1/jobs/{retried.json()['id']}", params={"after_log_id": first_log})
    ).json()
    assert all(entry["id"] > first_log for entry in tail["logs"])

    status = (await client.get("/api/v1/system/status")).json()
    assert {s["name"] for s in status["schedules"]} == {
        "wartung.sitzungen",
        "wartung.jobs",
        "ssh.alle",
        "snmp.alle",
        "bericht.gesamt",
        "update.pruefen",
    }
    summary = (await client.get("/api/v1/system/summary")).json()
    assert summary["networks"] == 0

    audit = (await client.get("/api/v1/audit", params={"action": "job.started"})).json()
    assert audit["items"]


async def test_failed_jobs_can_be_listed_and_deleted(app: FastAPI, client: AsyncClient) -> None:
    from nexora.db.models import Role

    await make_user(app, "admin")
    await make_user(app, "leser", Role.READONLY)
    async with app.state.session_factory() as db:
        jobs = [
            Job(
                kind="test.once",
                idempotent=False,
                status=JobStatus.FAILED,
                finished_at=text("now()"),
            ),
            Job(
                kind="test.once",
                idempotent=False,
                status=JobStatus.INTERRUPTED,
                finished_at=text("now()"),
            ),
            Job(
                kind="test.once",
                idempotent=False,
                status=JobStatus.FAILED,
                finished_at=text("now() - interval '3 days'"),
            ),
            Job(kind="test.once", idempotent=False, status=JobStatus.QUEUED),
        ]
        db.add_all(jobs)
        await db.commit()
        failed, interrupted, old, queued = (j.id for j in jobs)

    await logged_in(client, "leser")
    listed = await client.get("/api/v1/jobs/recent-failures")
    assert {j["id"] for j in listed.json()} == {str(failed), str(interrupted)}
    assert (await client.delete(f"/api/v1/jobs/{failed}", headers=csrf(client))).status_code == 403
    assert (
        await client.post("/api/v1/jobs/recent-failures/clear", headers=csrf(client))
    ).status_code == 403
    await client.post("/api/v1/auth/logout", headers=csrf(client))

    await logged_in(client, "admin")
    assert (await client.delete(f"/api/v1/jobs/{queued}", headers=csrf(client))).status_code == 409
    assert (await client.delete(f"/api/v1/jobs/{failed}", headers=csrf(client))).status_code == 204
    assert (await client.delete(f"/api/v1/jobs/{failed}", headers=csrf(client))).status_code == 404
    left = await client.get("/api/v1/jobs/recent-failures")
    assert [j["id"] for j in left.json()] == [str(interrupted)]

    cleared = await client.post("/api/v1/jobs/recent-failures/clear", headers=csrf(client))
    assert cleared.json() == {"deleted": 1}
    assert (await client.get("/api/v1/jobs/recent-failures")).json() == []
    # ältere Jobs bleiben, der wartende ebenfalls
    assert (await client.get(f"/api/v1/jobs/{old}")).status_code == 200
    assert (await client.get(f"/api/v1/jobs/{queued}")).status_code == 200
    summary = (await client.get("/api/v1/system/summary")).json()
    assert summary["failed_jobs_24h"] == 0
    audit = (await client.get("/api/v1/audit", params={"action": "job.cleared"})).json()
    assert audit["items"]


async def test_job_list_pagination(app: FastAPI, client: AsyncClient) -> None:
    await make_user(app, "admin")
    await logged_in(client, "admin")
    for _ in range(5):
        await _enqueue(app, "test.idempotent")
    seen: list[str] = []
    cursor = None
    while True:
        params: dict[str, Any] = {"limit": 2}
        if cursor:
            params["cursor"] = cursor
        page = (await client.get("/api/v1/jobs", params=params)).json()
        seen += [j["id"] for j in page["items"]]
        cursor = page["next_cursor"]
        if not cursor:
            break
    assert len(seen) == len(set(seen)) == 5
    assert (await client.get("/api/v1/jobs", params={"cursor": "x"})).status_code == 422


async def test_dedupe_survives_generic_plan(app: FastAPI) -> None:
    """Regression: ON CONFLICT mit partiellem Index auch nach >5 Ausführungen (generischer Plan)."""
    async with app.state.session_factory() as db:
        for i in range(10):
            job = await queue.enqueue(db, "test.idempotent", {}, dedupe_key=f"gen-plan-{i}")
            assert job is not None
            duplicate = await queue.enqueue(db, "test.idempotent", {}, dedupe_key=f"gen-plan-{i}")
            assert duplicate is None
        await db.rollback()
