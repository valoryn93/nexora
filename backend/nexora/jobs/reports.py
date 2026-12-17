"""Jobs „Bericht erstellen“ und „Wöchentlicher Gesamtbericht“."""

from __future__ import annotations

import asyncio
import uuid
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict

from nexora.core import clock
from nexora.db.models import Asset, Report
from nexora.jobs.context import JobContext, JobFailed
from nexora.jobs.registry import JobSpec, register
from nexora.reports import data as report_data
from nexora.reports import pdf
from nexora.services import reports as report_service


class ReportPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    scope: Literal["all", "asset"] = "all"
    asset_id: uuid.UUID | None = None
    detail: Literal["compact", "full"] = "full"
    requested_by: uuid.UUID | None = None


async def _generate(ctx: JobContext, payload: ReportPayload) -> dict[str, Any]:
    settings = ctx.settings.reports
    directory = settings.directory
    try:
        directory.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise JobFailed(f"Berichtsverzeichnis {directory} nicht nutzbar: {exc}") from None
    async with ctx.session_factory() as db:
        name = None
        if payload.scope == "asset":
            asset = await db.get(Asset, payload.asset_id) if payload.asset_id else None
            if asset is None:
                raise JobFailed("Das Asset gibt es nicht mehr.")
            name = asset.name
        try:
            content = await report_data.collect(
                db, payload.asset_id if payload.scope == "asset" else None
            )
        except LookupError as exc:
            raise JobFailed(str(exc)) from None
    await ctx.progress(30)
    now = clock.utcnow()
    compact = payload.scope == "all" and payload.detail == "compact"
    if compact:
        content.title = f"{content.title} – Kurzfassung"
    filename = report_service.filename_for(payload.scope, name, now, payload.detail)
    tmp = directory / f".{filename}.part"
    await ctx.log(f"Erstelle {content.title} mit {len(content.assets)} Asset(s) …")
    try:
        await asyncio.to_thread(
            pdf.render,
            content,
            tmp,
            generated_at=now.astimezone(),
            compact=compact,
        )
        size = report_service.finalize(directory, tmp, filename)
    except OSError as exc:
        tmp.unlink(missing_ok=True)
        raise JobFailed(f"Bericht konnte nicht gespeichert werden: {exc}") from None
    await ctx.progress(90)
    async with ctx.session_factory() as db:
        report = Report(
            scope=payload.scope,
            asset_id=payload.asset_id if payload.scope == "asset" else None,
            title=content.title[:200],
            filename=filename,
            size_bytes=size,
            created_by=payload.requested_by,
        )
        db.add(report)
        removed = await report_service.apply_retention(db, settings)
        await db.commit()
    await ctx.log(f"Bericht {filename} ({size} Bytes) gespeichert.")
    if removed:
        await ctx.log(
            f"{removed} alte Bericht(e) entfernt (älter als {settings.retention_days} Tage)."
        )
    return {
        "report_id": str(report.id),
        "filename": filename,
        "size_bytes": size,
        "removed": removed,
    }


async def generate(ctx: JobContext) -> dict[str, Any]:
    payload = ctx.payload
    if not isinstance(payload, ReportPayload):  # pragma: no cover - vom Worker geprüft
        raise JobFailed("Ungültige Parameter.")
    return await _generate(ctx, payload)


async def scheduled(ctx: JobContext) -> dict[str, Any]:
    return await _generate(ctx, ReportPayload(scope="all"))


register(
    JobSpec(
        kind="report.generate",
        label="PDF-Bericht erstellen",
        handler=generate,
        idempotent=True,
        max_attempts=2,
        payload_model=ReportPayload,
    )
)
register(
    JobSpec(
        kind="report.scheduled",
        label="Gesamtbericht (PDF)",
        handler=scheduled,
        idempotent=True,
        max_attempts=2,
        manual=True,
    )
)
