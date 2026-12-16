"""Worker-Prozess: holt Jobs ab, führt sie aus, verlängert Leases, plant Wiederholungen.

Ablauf je Job:

1. Abholen per ``SELECT … FOR UPDATE SKIP LOCKED`` – mehrere Worker bekommen nie
   denselben Job.
2. Während der Ausführung verlängert ein Heartbeat die Lease. Verliert der Worker
   die Lease (z. B. nach langer Unterbrechung), bricht er die Ausführung ab.
3. Ergebnis: ``succeeded``; bei Fehlern ``queued`` (nur idempotente Jobs mit
   verbleibenden Versuchen) oder ``failed``; bei Abbruch ``cancelled``.

Der Reaper erkennt Jobs, deren Lease abgelaufen ist (Worker abgestürzt). Idempotente
Jobs werden neu eingeplant, alle anderen auf ``interrupted`` gesetzt – sie werden nie
blind wiederholt.

Der Scheduler legt fällige wiederkehrende Jobs an. Er läuft im Worker-Prozess; eine
Advisory-Sperre sorgt dafür, dass bei mehreren Workern nur einer plant.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import signal
import socket
import uuid
from collections.abc import Awaitable, Callable
from datetime import timedelta
from typing import Any

from pydantic import ValidationError
from sqlalchemy import func, or_, select, text, update
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from nexora import __version__
from nexora.core.config import Settings
from nexora.core.logging import redact_text
from nexora.db.models import Job, JobLog, JobSchedule, JobStatus, WorkerHeartbeat
from nexora.db.session import create_engine
from nexora.jobs import queue, registry
from nexora.jobs.context import JobCancelled, JobContext, JobFailed

logger = logging.getLogger("nexora.worker")

_SCHEDULER_LOCK_KEY = 0x4E45585343484544 % (2**63)  # "NEXSCHED"
MAX_BACKOFF_SECONDS = 3600


def backoff_seconds(attempt: int) -> int:
    """Wartezeit vor dem nächsten Versuch: 30 s, 60 s, 120 s … höchstens eine Stunde."""
    return int(min(MAX_BACKOFF_SECONDS, 30 * 2 ** max(0, attempt - 1)))


class LeaseLost(Exception):
    """Der Worker hat die Lease verloren; ein anderer Worker darf den Job übernehmen."""


class Worker:
    def __init__(
        self,
        settings: Settings,
        *,
        engine: AsyncEngine | None = None,
        worker_id: str | None = None,
    ) -> None:
        self.settings = settings
        self.jobs = settings.jobs
        self._own_engine = engine is None
        self.engine = engine or create_engine(settings.database)
        self.session_factory = async_sessionmaker(self.engine, expire_on_commit=False)
        self.worker_id = worker_id or f"{socket.gethostname()}:{os.getpid()}:{uuid.uuid4().hex[:6]}"
        self._stop = asyncio.Event()
        self._current: asyncio.Task[Any] | None = None
        self._current_job: uuid.UUID | None = None

    # ------------------------------------------------------------------ Steuerung

    def request_stop(self) -> None:
        self._stop.set()

    async def run(self) -> None:
        """Hauptschleife bis ``request_stop`` (oder SIGTERM/SIGINT)."""
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGTERM, signal.SIGINT):
            with contextlib.suppress(NotImplementedError, RuntimeError):
                loop.add_signal_handler(sig, self.request_stop)
        logger.info("Worker gestartet", extra={"worker_id": self.worker_id, "version": __version__})
        await self._heartbeat_worker()
        background = [
            asyncio.create_task(
                self._periodic(self.jobs.heartbeat_seconds, self._heartbeat_worker)
            ),
            asyncio.create_task(self._periodic(self.jobs.reaper_interval_seconds, self.reap)),
            asyncio.create_task(
                self._periodic(self.jobs.scheduler_interval_seconds, self.schedule)
            ),
        ]
        try:
            while not self._stop.is_set():
                processed = await self._guard("Job-Ausführung", self.run_once)
                if not processed:
                    with contextlib.suppress(TimeoutError):
                        await asyncio.wait_for(self._stop.wait(), self.jobs.poll_interval_seconds)
        finally:
            for task in background:
                task.cancel()
            await asyncio.gather(*background, return_exceptions=True)
            await self._unregister()
            if self._own_engine:
                await self.engine.dispose()
            logger.info("Worker beendet", extra={"worker_id": self.worker_id})

    async def _periodic(self, interval: float, action: Callable[[], Awaitable[Any]]) -> None:
        while not self._stop.is_set():
            await self._guard(action.__name__, action)
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._stop.wait(), interval)

    async def _guard(self, name: str, action: Callable[[], Awaitable[Any]]) -> Any:
        """Fehler einer Hintergrundaufgabe protokollieren, ohne den Worker zu beenden.

        Typischer Fall: Datenbank kurz nicht erreichbar. Die Aufgabe läuft beim nächsten
        Intervall erneut.
        """
        try:
            return await action()
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Fehler in Worker-Aufgabe %s", name)
            await asyncio.sleep(1)
            return None

    # ------------------------------------------------------------------ Lebenszeichen

    async def _heartbeat_worker(self) -> None:
        async with self.session_factory() as db:
            stmt = select(WorkerHeartbeat).where(WorkerHeartbeat.worker_id == self.worker_id)
            beat = (await db.execute(stmt)).scalar_one_or_none()
            if beat is None:
                db.add(
                    WorkerHeartbeat(
                        worker_id=self.worker_id,
                        hostname=socket.gethostname(),
                        pid=os.getpid(),
                        version=__version__,
                        started_at=func.now(),
                        last_seen_at=func.now(),
                        current_job_id=self._current_job,
                    )
                )
            else:
                beat.last_seen_at = func.now()
                beat.current_job_id = self._current_job
            await db.commit()

    async def _unregister(self) -> None:
        with contextlib.suppress(Exception):
            async with self.session_factory() as db:
                beat = await db.get(WorkerHeartbeat, self.worker_id)
                if beat is not None:
                    await db.delete(beat)
                await db.commit()

    # ------------------------------------------------------------------ Abholen

    async def claim(self) -> Job | None:
        async with self.session_factory() as db:
            candidate = (
                select(Job.id)
                .where(Job.status == JobStatus.QUEUED, Job.run_after <= func.now())
                .order_by(Job.priority.desc(), Job.run_after, Job.created_at)
                .limit(1)
                .with_for_update(skip_locked=True)
                .scalar_subquery()
            )
            job = (
                await db.execute(
                    update(Job)
                    .where(Job.id == candidate)
                    .values(
                        status=JobStatus.RUNNING,
                        worker_id=self.worker_id,
                        lease_until=func.now() + timedelta(seconds=self.jobs.lease_seconds),
                        attempts=Job.attempts + 1,
                        started_at=func.coalesce(Job.started_at, func.now()),
                        error=None,
                    )
                    .returning(Job)
                )
            ).scalar_one_or_none()
            await db.commit()
            return job

    async def run_once(self) -> bool:
        """Führt höchstens einen Job aus. ``True``, wenn ein Job bearbeitet wurde."""
        job = await self.claim()
        if job is None:
            return False
        await self.execute(job)
        return True

    # ------------------------------------------------------------------ Ausführen

    async def execute(self, job: Job) -> None:
        spec = registry.get(job.kind)
        if spec is None:
            await self._finish(job, JobStatus.FAILED, error=f"Unbekannte Job-Art: {job.kind}")
            return
        try:
            payload = spec.payload_model.model_validate(job.payload)
        except ValidationError as exc:
            await self._finish(job, JobStatus.FAILED, error=f"Ungültige Parameter: {exc}")
            return

        ctx = JobContext(
            job_id=job.id,
            payload=payload,
            attempt=job.attempts,
            session_factory=self.session_factory,
            settings=self.settings,
        )
        self._current_job = job.id
        await ctx.log(f"Start (Versuch {job.attempts} von {job.max_attempts}) auf {self.worker_id}")
        handler_task = asyncio.create_task(spec.handler(ctx))
        lease_task = asyncio.create_task(self._keep_lease(job.id, handler_task))
        stop_task = asyncio.create_task(self._stop.wait())
        try:
            await asyncio.wait({handler_task, stop_task}, return_when=asyncio.FIRST_COMPLETED)
            if not handler_task.done():
                # Herunterfahren: dem Job eine Frist geben, dann abbrechen.
                await ctx.log("Worker fährt herunter; warte auf Abschluss.", level="warning")
                done, _ = await asyncio.wait(
                    {handler_task}, timeout=self.jobs.shutdown_grace_seconds
                )
                if not done:
                    handler_task.cancel()
            try:
                result = await handler_task
            except JobCancelled:
                await ctx.log("Job abgebrochen.", level="warning")
                await self._finish(job, JobStatus.CANCELLED)
            except JobFailed as exc:
                message = redact_text(str(exc))
                await ctx.log(f"Fehler: {message}", level="error")
                await self._finish(job, JobStatus.FAILED, error=message)
            except asyncio.CancelledError:
                if lease_task.done() and isinstance(lease_task.exception(), LeaseLost):
                    logger.warning(
                        "Lease verloren, Job wird nicht abgeschlossen",
                        extra={"job_id": str(job.id)},
                    )
                    return
                await self._interrupted(job, ctx, "Worker wurde beendet.")
            except Exception as exc:
                message = redact_text(f"{type(exc).__name__}: {exc}")
                logger.exception("Job fehlgeschlagen", extra={"job_id": str(job.id)})
                await ctx.log(f"Fehler: {message}", level="error")
                await self._failed(job, message)
            else:
                await ctx.log("Erfolgreich abgeschlossen.")
                await self._finish(job, JobStatus.SUCCEEDED, result=result or {})
        finally:
            stop_task.cancel()
            lease_task.cancel()
            await asyncio.gather(stop_task, lease_task, return_exceptions=True)
            self._current_job = None

    async def _keep_lease(self, job_id: uuid.UUID, handler: asyncio.Task[Any]) -> None:
        interval = max(1.0, self.jobs.lease_seconds / 3)
        while not handler.done():
            await asyncio.sleep(interval)
            async with self.session_factory() as db:
                result = await db.execute(
                    update(Job)
                    .where(
                        Job.id == job_id,
                        Job.worker_id == self.worker_id,
                        Job.status == JobStatus.RUNNING,
                    )
                    .values(lease_until=func.now() + timedelta(seconds=self.jobs.lease_seconds))
                )
                await db.commit()
            if (result.rowcount or 0) == 0:  # type: ignore[attr-defined]
                handler.cancel()
                raise LeaseLost(str(job_id))

    # ------------------------------------------------------------------ Abschließen

    async def _owned_update(self, job: Job, **values: Any) -> None:
        """Ändert den Job nur, solange dieser Worker ihn noch besitzt."""
        async with self.session_factory() as db:
            await db.execute(
                update(Job)
                .where(
                    Job.id == job.id,
                    Job.worker_id == self.worker_id,
                    Job.status == JobStatus.RUNNING,
                )
                .values(**values)
            )
            await db.commit()

    async def _finish(
        self,
        job: Job,
        status: JobStatus,
        *,
        result: dict[str, Any] | None = None,
        error: str | None = None,
    ) -> None:
        await self._owned_update(
            job,
            status=status,
            finished_at=func.now(),
            lease_until=None,
            result=result,
            error=error,
            progress=100 if status == JobStatus.SUCCEEDED else Job.progress,
        )

    async def _failed(self, job: Job, message: str) -> None:
        if job.idempotent and job.attempts < job.max_attempts:
            delay = backoff_seconds(job.attempts)
            await self._owned_update(
                job,
                status=JobStatus.QUEUED,
                lease_until=None,
                worker_id=None,
                error=message,
                run_after=func.now() + timedelta(seconds=delay),
            )
            await self._log(job.id, "warning", f"Neuer Versuch in {delay} s.")
        else:
            await self._finish(job, JobStatus.FAILED, error=message)

    async def _interrupted(self, job: Job, ctx: JobContext, reason: str) -> None:
        if job.idempotent and job.attempts < job.max_attempts:
            await self._owned_update(
                job,
                status=JobStatus.QUEUED,
                lease_until=None,
                worker_id=None,
                error=reason,
            )
            await ctx.log(f"{reason} Job wird erneut eingeplant.", level="warning")
        else:
            await ctx.log(
                f"{reason} Nicht idempotent – Entscheidung durch Admin nötig.", level="error"
            )
            await self._finish(job, JobStatus.INTERRUPTED, error=reason)

    async def _log(self, job_id: uuid.UUID, level: str, message: str) -> None:
        async with self.session_factory() as db:
            db.add(JobLog(job_id=job_id, level=level, message=message))
            await db.commit()

    # ------------------------------------------------------------------ Reaper

    async def reap(self) -> int:
        """Behandelt Jobs, deren Worker ausgefallen ist (Lease abgelaufen)."""
        async with self.session_factory() as db:
            orphans = list(
                (
                    await db.execute(
                        select(Job)
                        .where(Job.status == JobStatus.RUNNING, Job.lease_until < func.now())
                        .with_for_update(skip_locked=True)
                    )
                ).scalars()
            )
            for job in orphans:
                previous = job.worker_id
                if job.idempotent and job.attempts < job.max_attempts:
                    job.status = JobStatus.QUEUED
                    job.worker_id = None
                    job.lease_until = None
                    job.error = "Worker ausgefallen; erneut eingeplant."
                    message = f"Worker {previous} antwortet nicht mehr; Job erneut eingeplant."
                else:
                    job.status = JobStatus.INTERRUPTED
                    job.finished_at = func.now()
                    job.lease_until = None
                    job.error = "Worker ausgefallen; nicht idempotent, keine Wiederholung."
                    message = (
                        f"Worker {previous} antwortet nicht mehr. Der Job wird nicht "
                        "automatisch wiederholt – bitte Zustand prüfen und neu starten."
                    )
                db.add(JobLog(job_id=job.id, level="error", message=message))
            await db.commit()
        if orphans:
            logger.warning("Verwaiste Jobs behandelt", extra={"count": len(orphans)})
        return len(orphans)

    # ------------------------------------------------------------------ Scheduler

    async def schedule(self) -> int:
        """Legt fällige wiederkehrende Jobs an. Gibt die Anzahl neuer Jobs zurück."""
        created = 0
        async with self.session_factory() as db:
            locked = (
                await db.execute(
                    text("SELECT pg_try_advisory_xact_lock(:key)"), {"key": _SCHEDULER_LOCK_KEY}
                )
            ).scalar_one()
            if not locked:
                return 0
            due = list(
                (
                    await db.execute(
                        select(JobSchedule).where(
                            JobSchedule.enabled.is_(True),
                            or_(
                                JobSchedule.last_enqueued_at.is_(None),
                                JobSchedule.last_enqueued_at
                                + func.make_interval(0, 0, 0, 0, 0, 0, JobSchedule.interval_seconds)
                                <= func.now(),
                            ),
                        )
                    )
                ).scalars()
            )
            for item in due:
                if registry.get(item.kind) is None:
                    logger.error("Zeitplan mit unbekannter Job-Art", extra={"schedule": item.name})
                    continue
                job = await queue.enqueue(
                    db, item.kind, item.payload, dedupe_key=f"schedule:{item.name}"
                )
                # Läuft der vorige Lauf noch, wird nicht erneut eingereiht; der Zeitplan
                # rückt trotzdem vor, damit kein Stau entsteht.
                item.last_enqueued_at = func.now()
                created += job is not None
            await db.commit()
        return created


async def run_worker(settings: Settings) -> None:
    await Worker(settings).run()


def worker_status_query(stale_after: timedelta) -> Any:
    """Workers mit Lebenszeichen innerhalb von ``stale_after``."""
    return select(WorkerHeartbeat).where(WorkerHeartbeat.last_seen_at > func.now() - stale_after)


async def oldest_queued_age_seconds(db: AsyncSession) -> float | None:
    value = (
        await db.execute(
            select(func.extract("epoch", func.now() - func.min(Job.run_after))).where(
                Job.status == JobStatus.QUEUED, Job.run_after <= func.now()
            )
        )
    ).scalar_one_or_none()
    return float(value) if value is not None else None
