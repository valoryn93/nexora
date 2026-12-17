"""PDF-Berichte: erstellen lassen, auflisten, herunterladen, löschen."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Request, Response, status
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from nexora.api.deps import AdminPrincipal, Db, UserPrincipal
from nexora.api.schemas import Input
from nexora.core.config import Settings
from nexora.core.errors import NotFoundError
from nexora.db.models import Report
from nexora.services import reports

router = APIRouter(prefix="/reports", tags=["reports"])


class ReportIn(Input):
    scope: Literal["all", "asset"] = "all"
    asset_id: uuid.UUID | None = None
    # Kurzfassung: Überblick und Inventartabelle; vollständig: zusätzlich je Asset ein Steckbrief
    detail: Literal["compact", "full"] = "full"


class BulkDeleteIn(Input):
    ids: list[uuid.UUID] = Field(min_length=1, max_length=500)


class BulkDeleteOut(BaseModel):
    deleted: int
    errors: list[str]


class ReportOut(BaseModel):
    id: uuid.UUID
    scope: str
    asset_id: uuid.UUID | None
    title: str
    filename: str
    size_bytes: int
    created_at: datetime

    @classmethod
    def of(cls, r: Report) -> ReportOut:
        return cls(
            id=r.id,
            scope=r.scope,
            asset_id=r.asset_id,
            title=r.title,
            filename=r.filename,
            size_bytes=r.size_bytes,
            created_at=r.created_at,
        )


class JobRef(BaseModel):
    job_id: uuid.UUID


def _settings(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    return settings


@router.get("", response_model=list[ReportOut])
async def list_reports(_: UserPrincipal, db: Db) -> list[ReportOut]:
    return [ReportOut.of(r) for r in await reports.list_reports(db)]


@router.post("", response_model=JobRef, status_code=status.HTTP_202_ACCEPTED)
async def create_report(body: ReportIn, principal: AdminPrincipal, db: Db) -> JobRef:
    job = await reports.start(db, body.scope, body.asset_id, principal.user, body.detail)
    return JobRef(job_id=job.id)


@router.post("/bulk-delete", response_model=BulkDeleteOut)
async def bulk_delete(
    body: BulkDeleteIn, principal: AdminPrincipal, db: Db, request: Request
) -> BulkDeleteOut:
    deleted, errors = await reports.delete_many(
        db, _settings(request).reports, body.ids, principal.user
    )
    return BulkDeleteOut(deleted=deleted, errors=errors)


@router.get("/{report_id}/download")
async def download(
    report_id: uuid.UUID,
    _: UserPrincipal,
    db: Db,
    request: Request,
    inline: bool = False,
) -> FileResponse:
    report = await reports.get_report(db, report_id)
    path = reports.path_of(_settings(request).reports, report)
    if not path.is_file():
        raise NotFoundError("Die Berichtsdatei fehlt (gelöscht oder Verzeichnis geändert).")
    headers = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}
    if inline:
        # Vorschau im Browser: der PDF-Betrachter des Browsers braucht object-src.
        headers["Content-Security-Policy"] = (
            "default-src 'none'; object-src 'self'; frame-ancestors 'none'"
        )
    return FileResponse(
        path,
        media_type="application/pdf",
        filename=report.filename,
        content_disposition_type="inline" if inline else "attachment",
        headers=headers,
    )


@router.delete("/{report_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_report(
    report_id: uuid.UUID, principal: AdminPrincipal, db: Db, request: Request
) -> Response:
    report = await reports.get_report(db, report_id)
    await reports.delete_report(db, _settings(request).reports, report, principal.user)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
