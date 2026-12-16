"""Laufzeitkontext eines Jobs: Protokoll, Fortschritt, Abbruchprüfung, Datenbank."""

from __future__ import annotations

import logging
import uuid
from typing import Any

from pydantic import BaseModel
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from nexora.core.config import Settings
from nexora.core.logging import redact_text
from nexora.db.models import Job, JobLog

logger = logging.getLogger("nexora.jobs")

MAX_LOG_MESSAGE = 4000


class JobFailed(Exception):
    """Endgültiger Fehler: ein neuer Versuch würde nichts ändern (z. B. Token ungültig)."""


class JobCancelled(Exception):
    """Der Job wurde abgebrochen (vom Admin oder beim Herunterfahren)."""


class JobContext:
    def __init__(
        self,
        *,
        job_id: uuid.UUID,
        payload: BaseModel,
        attempt: int,
        session_factory: async_sessionmaker[AsyncSession],
        settings: Settings,
    ) -> None:
        self.job_id = job_id
        self.payload = payload
        self.attempt = attempt
        self.session_factory = session_factory
        self.settings = settings

    async def log(self, message: str, level: str = "info", **fields: Any) -> None:
        """Schreibt eine Zeile ins Job-Protokoll (sofort sichtbar) und ins Systemlog."""
        text = redact_text(message)[:MAX_LOG_MESSAGE]
        async with self.session_factory() as db:
            db.add(JobLog(job_id=self.job_id, level=level, message=text))
            await db.commit()
        logger.log(
            logging.getLevelNamesMapping().get(level.upper(), logging.INFO),
            text,
            extra={"job_id": str(self.job_id), **fields},
        )

    async def progress(self, percent: int) -> None:
        async with self.session_factory() as db:
            await db.execute(
                update(Job).where(Job.id == self.job_id).values(progress=max(0, min(100, percent)))
            )
            await db.commit()

    async def check_cancelled(self) -> None:
        """An sicheren Stellen aufrufen; wirft :class:`JobCancelled` bei Abbruchwunsch."""
        async with self.session_factory() as db:
            requested = (
                await db.execute(select(Job.cancel_requested).where(Job.id == self.job_id))
            ).scalar_one_or_none()
        if requested:
            raise JobCancelled("Abbruch angefordert")
