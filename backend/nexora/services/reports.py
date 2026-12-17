"""PDF-Berichte: anstoßen, auflisten, herunterladen, aufräumen."""

from __future__ import annotations

import contextlib
import re
import uuid
from datetime import datetime, timedelta
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from nexora.core import clock
from nexora.core.config import ReportSettings
from nexora.core.errors import ConflictError, NotFoundError, ServiceUnavailableError
from nexora.db.models import Asset, Job, Report, User
from nexora.jobs import queue
from nexora.services import audit

_SLUG = re.compile(r"[^a-z0-9]+")


def slug(value: str) -> str:
    text = value.lower()
    for old, new in (("ä", "ae"), ("ö", "oe"), ("ü", "ue"), ("ß", "ss")):
        text = text.replace(old, new)
    return _SLUG.sub("-", text).strip("-")[:60] or "asset"


def filename_for(scope: str, name: str | None, when: datetime, detail: str = "full") -> str:
    stamp = when.strftime("%Y%m%d-%H%M%S")
    middle = (
        ("gesamt" if detail == "full" else "kurz")
        if scope == "all"
        else f"asset-{slug(name or '')}"
    )
    return f"nexora-{middle}-{stamp}-{uuid.uuid4().hex[:6]}.pdf"


def path_of(settings: ReportSettings, report: Report) -> Path:
    """Pfad der Datei; nur einfache Dateinamen innerhalb des Berichtsverzeichnisses."""
    base = settings.directory.resolve()
    candidate = (base / report.filename).resolve()
    if candidate.parent != base or "/" in report.filename or report.filename.startswith("."):
        raise NotFoundError("Der Bericht ist nicht verfügbar.")
    return candidate


async def start(
    db: AsyncSession,
    scope: str,
    asset_id: uuid.UUID | None,
    actor: User | None,
    detail: str = "full",
) -> Job:
    if scope == "asset":
        if asset_id is None or await db.get(Asset, asset_id) is None:
            raise NotFoundError("Das Asset gibt es nicht.")
    else:
        asset_id = None
    job = await queue.enqueue(
        db,
        "report.generate",
        {
            "scope": scope,
            "asset_id": str(asset_id) if asset_id else None,
            "detail": detail,
            "requested_by": str(actor.id) if actor else None,
        },
        created_by=actor.id if actor else None,
        dedupe_key=f"report:{scope}:{asset_id or 'all'}",
    )
    if job is None:
        raise ConflictError("Dieser Bericht wird bereits erstellt.")
    if actor is not None:
        await audit.record(
            db,
            "report.requested",
            actor=actor,
            object_type="report",
            details={
                "scope": scope,
                "asset_id": str(asset_id) if asset_id else None,
                "detail": detail,
            },
        )
    return job


async def list_reports(db: AsyncSession, limit: int = 200) -> list[Report]:
    rows = await db.execute(select(Report).order_by(Report.created_at.desc()).limit(limit))
    return list(rows.scalars())


async def get_report(db: AsyncSession, report_id: uuid.UUID) -> Report:
    report = await db.get(Report, report_id)
    if report is None:
        raise NotFoundError("Den Bericht gibt es nicht.")
    return report


async def delete_report(
    db: AsyncSession, settings: ReportSettings, report: Report, actor: User
) -> None:
    path = path_of(settings, report)
    # Zuerst die Datei: scheitert das (Rechte), bleibt der Eintrag bestehen
    try:
        path.unlink(missing_ok=True)
    except OSError as exc:
        raise ServiceUnavailableError(
            f"Die Berichtsdatei konnte nicht gelöscht werden ({exc.strerror}). Die Gruppe "
            "nexora-api braucht Schreibrecht auf /var/lib/nexora/reports (Modus 2770)."
        ) from None
    await audit.record(
        db,
        "report.deleted",
        actor=actor,
        object_type="report",
        object_id=report.id,
        details={"filename": report.filename},
    )
    await db.delete(report)
    await db.flush()


async def delete_many(
    db: AsyncSession, settings: ReportSettings, ids: list[uuid.UUID], actor: User
) -> tuple[int, list[str]]:
    """Löscht mehrere Berichte; Fehler je Bericht werden gesammelt statt abzubrechen."""
    deleted, errors = 0, []
    for report_id in dict.fromkeys(ids):
        report = await db.get(Report, report_id)
        if report is None:
            continue
        try:
            await delete_report(db, settings, report, actor)
        except ServiceUnavailableError as exc:
            errors.append(f"{report.title}: {exc}")
        else:
            deleted += 1
    return deleted, errors


async def apply_retention(db: AsyncSession, settings: ReportSettings) -> int:
    """Löscht Berichte, die älter als die Aufbewahrungsfrist sind (Zeile und Datei)."""
    if settings.retention_days == 0:
        return 0
    cutoff = clock.utcnow() - timedelta(days=settings.retention_days)
    old = list((await db.execute(select(Report).where(Report.created_at < cutoff))).scalars())
    for report in old:
        # Zeile auch dann entfernen, wenn die Datei schon fehlt oder unzugänglich ist
        with contextlib.suppress(NotFoundError, OSError):
            path_of(settings, report).unlink(missing_ok=True)
        await db.delete(report)
    await db.flush()
    return len(old)


def finalize(directory: Path, tmp: Path, filename: str) -> int:
    """Macht die fertige Datei für die Gruppe lesbar (die API liefert sie aus) und
    benennt sie atomar um."""
    tmp.chmod(0o640)
    target = directory / filename
    tmp.replace(target)
    return target.stat().st_size
