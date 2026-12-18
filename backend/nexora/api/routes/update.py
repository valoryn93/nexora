"""Updates aus GitHub-Releases: Status, Prüfung, Token und Installation (nur Admins)."""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Request, Response, status
from pydantic import BaseModel, Field

from nexora import __version__
from nexora.api.deps import AdminPrincipal, Client, Db
from nexora.api.schemas import Input
from nexora.core.errors import ConflictError, ValidationFailed
from nexora.jobs import queue
from nexora.services import audit
from nexora.update import state
from nexora.update.github import TOKEN_RE, is_newer, parse_version

router = APIRouter(prefix="/system/update", tags=["system"])


class ReleaseOut(BaseModel):
    version: str
    notes: str = ""
    url: str | None = None
    published_at: str | None = None
    installable: bool = False


class RunOut(BaseModel):
    state: str
    version: str | None = None
    from_version: str | None = None
    step: str | None = None
    message: str | None = None
    requested_by: str | None = None
    started_at: str | None = None
    finished_at: str | None = None


class UpdateOut(BaseModel):
    current_version: str
    repository: str
    token_set: bool
    token_set_at: str | None
    latest: ReleaseOut | None
    checked_at: str | None
    check_error: str | None
    update_available: bool
    pending: bool
    run: RunOut | None
    log: list[str]


class TokenIn(Input):
    token: str = Field(min_length=20, max_length=255)


class InstallIn(Input):
    version: str = Field(min_length=5, max_length=20)


class CheckOut(BaseModel):
    job_id: uuid.UUID | None


def _settings(request: Request) -> Any:
    return request.app.state.settings.update


async def _overview(request: Request, db: Db) -> UpdateOut:
    settings = _settings(request)
    info = await state.token_info(db)
    latest = await state.latest(db)
    release = latest.get("release")
    run = state.run_status(settings)
    return UpdateOut(
        current_version=__version__,
        repository=settings.repository,
        token_set=info is not None,
        token_set_at=info.get("set_at") if info else None,
        latest=ReleaseOut.model_validate(release) if isinstance(release, dict) else None,
        checked_at=latest.get("checked_at"),
        check_error=latest.get("error"),
        update_available=isinstance(release, dict)
        and is_newer(str(release.get("version")), __version__),
        pending=state.request_pending(settings),
        run=RunOut.model_validate(run) if run and run.get("state") else None,
        log=state.log_tail(settings) if run else [],
    )


@router.get("", response_model=UpdateOut)
async def overview(_: AdminPrincipal, request: Request, db: Db) -> UpdateOut:
    return await _overview(request, db)


@router.post("/check", response_model=CheckOut, status_code=status.HTTP_202_ACCEPTED)
async def check_now(principal: AdminPrincipal, db: Db) -> CheckOut:
    job = await queue.enqueue(
        db, "update.check", {}, created_by=principal.user.id, dedupe_key="update.check"
    )
    return CheckOut(job_id=job.id if job else None)


@router.put("/token", status_code=status.HTTP_204_NO_CONTENT)
async def set_token(
    body: TokenIn, principal: AdminPrincipal, request: Request, db: Db, client: Client
) -> Response:
    token = body.token.strip()
    if not TOKEN_RE.fullmatch(token):
        raise ValidationFailed("Das sieht nicht nach einem GitHub-Token aus.")
    await state.set_token(db, request.app.state.secret_store, token)
    # Nie den Wert protokollieren
    await audit.record(db, "update.token_set", actor=principal.user, ip=client.ip)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.delete("/token", status_code=status.HTTP_204_NO_CONTENT)
async def delete_token(
    principal: AdminPrincipal, request: Request, db: Db, client: Client
) -> Response:
    if await state.delete_token(db, request.app.state.secret_store):
        await audit.record(db, "update.token_deleted", actor=principal.user, ip=client.ip)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/install", response_model=UpdateOut, status_code=status.HTTP_202_ACCEPTED)
async def install(
    body: InstallIn, principal: AdminPrincipal, request: Request, db: Db, client: Client
) -> UpdateOut:
    settings = _settings(request)
    if parse_version(body.version) is None or body.version.startswith("v"):
        raise ValidationFailed("Ungültige Versionsnummer.")
    release = (await state.latest(db)).get("release")
    if not isinstance(release, dict) or release.get("version") != body.version:
        raise ConflictError("Diese Version ist nicht die zuletzt gefundene – bitte neu prüfen.")
    if not is_newer(body.version, __version__):
        raise ConflictError(f"Version {body.version} ist nicht neuer als {__version__}.")
    if not release.get("installable"):
        raise ConflictError("Für dieses Release gibt es (noch) kein Installationspaket.")
    if state.run_active(settings):
        raise ConflictError("Ein Update läuft bereits.")
    try:
        state.write_request(settings, body.version, principal.user.username)
    except OSError:
        raise ConflictError(
            "Der Update-Auftrag konnte nicht abgelegt werden (Installation unvollständig?)."
        ) from None
    await audit.record(
        db,
        "update.requested",
        actor=principal.user,
        ip=client.ip,
        details={"from": __version__, "to": body.version},
    )
    return await _overview(request, db)
