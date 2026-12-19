"""SSH-Discovery: Schlüssel, Setup-Skript, Ziele, Hostkeys, Pakete."""

from __future__ import annotations

import hashlib
import uuid
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Header, Query, Request, Response, status
from pydantic import BaseModel, Field, StringConstraints

from nexora.api.deps import AdminPrincipal, Client, Db, UserPrincipal, parse_if_match
from nexora.api.schemas import Input
from nexora.api.schemas_inventory import AssetRef
from nexora.core.config import Settings
from nexora.core.errors import NotFoundError, ValidationFailed
from nexora.db.models import Asset, AssetPackage, SshTarget
from nexora.services import ssh
from nexora.services.secrets import SecretStore

router = APIRouter(tags=["ssh"])

Fingerprint = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=10, max_length=100)
]


class IdentityOut(BaseModel):
    public_key: str
    fingerprint: str
    created_at: datetime


class IdentityIn(Input):
    rotate: bool = False


class SetupOut(BaseModel):
    source: str | None
    default_source: str | None
    script: str | None
    helper: str
    # Für den Ein-Befehl-Aufruf auf dem Zielsystem (Abruf ohne Anmeldung, nur mit Token).
    token: str | None = None
    script_sha256: str | None = None


class TargetOut(BaseModel):
    asset: AssetRef
    enabled: bool
    configured: bool
    address: str | None
    effective_address: str | None
    port: int
    username: str
    host_key_fingerprint: str | None
    pending_fingerprint: str | None
    last_run_at: datetime | None
    last_status: str | None
    last_message: str | None
    version: int

    @classmethod
    def of(cls, asset: Asset, target: SshTarget | None, primary: str | None) -> TargetOut:
        address = str(target.address) if target and target.address is not None else None
        return cls(
            asset=AssetRef(id=asset.id, name=asset.name, asset_type=asset.asset_type),
            enabled=bool(target and target.enabled),
            configured=target is not None,
            address=address,
            effective_address=address or primary,
            port=target.port if target else 22,
            username=target.username if target else "nexora-ro",
            host_key_fingerprint=target.host_key_fingerprint if target else None,
            pending_fingerprint=target.pending_fingerprint if target else None,
            last_run_at=target.last_run_at if target else None,
            last_status=target.last_status if target else None,
            last_message=target.last_message if target else None,
            version=target.version if target else 0,
        )


class EnableIn(Input):
    asset_ids: list[uuid.UUID] = Field(min_length=1, max_length=500)
    enabled: bool


class TargetUpdateIn(Input):
    address: Annotated[str, StringConstraints(strip_whitespace=True, max_length=45)] | None = None
    port: int | None = Field(default=None, ge=1, le=65535)
    username: (
        Annotated[
            str, StringConstraints(strip_whitespace=True, pattern=r"^[a-z_][a-z0-9_-]{0,31}$")
        ]
        | None
    ) = None


class ConfirmIn(Input):
    fingerprint: Fingerprint


class ConfirmItem(Input):
    asset_id: uuid.UUID
    fingerprint: Fingerprint


class BulkConfirmIn(Input):
    items: list[ConfirmItem] = Field(min_length=1, max_length=500)


class BulkResult(BaseModel):
    asset_id: uuid.UUID
    ok: bool
    error: str | None = None


class JobRef(BaseModel):
    job_id: uuid.UUID


class SettingsOut(BaseModel):
    interval_minutes: int
    last_enqueued_at: datetime | None


class SettingsIn(Input):
    interval_minutes: int = Field(ge=0, le=10080)


class PackageOut(BaseModel):
    name: str
    arch: str
    version: str
    upgradable_to: str | None
    upgrade_origin: str | None
    security: bool

    @classmethod
    def of(cls, p: AssetPackage) -> PackageOut:
        return cls(
            name=p.name,
            arch=p.arch,
            version=p.version,
            upgradable_to=p.upgradable_to,
            upgrade_origin=p.upgrade_origin,
            security="security" in (p.upgrade_origin or ""),
        )


def _store(request: Request) -> SecretStore:
    store: SecretStore = request.app.state.secret_store
    return store


async def _target_out(db: Db, asset_id: uuid.UUID) -> TargetOut:
    asset = await db.get(Asset, asset_id)
    if asset is None:
        raise ValidationFailed("Das Asset gibt es nicht.")
    target = await db.get(SshTarget, asset_id)
    return TargetOut.of(asset, target, await ssh.primary_address(db, asset_id))


# ------------------------------------------------------------------ Schlüssel und Skript


@router.get("/ssh/identity", response_model=IdentityOut | None)
async def get_identity(_: UserPrincipal, db: Db) -> IdentityOut | None:
    identity = await ssh.get_identity(db)
    return IdentityOut.model_validate(identity, from_attributes=True) if identity else None


@router.post("/ssh/identity", response_model=IdentityOut)
async def create_identity(
    body: IdentityIn, principal: AdminPrincipal, db: Db, request: Request, client: Client
) -> IdentityOut:
    identity = await ssh.create_identity(
        db, _store(request), principal.user, rotate=body.rotate, ip=client.ip
    )
    return IdentityOut.model_validate(identity, from_attributes=True)


@router.get("/ssh/setup", response_model=SetupOut)
async def setup(
    _: AdminPrincipal,
    db: Db,
    request: Request,
    source: Annotated[str | None, Query(max_length=50)] = None,
) -> SetupOut:
    settings: Settings = request.app.state.settings
    default = ssh.default_source(settings.ssh.install_conf)
    chosen = source.strip() if source and source.strip() else default
    identity = await ssh.get_identity(db)
    script = ssh.setup_script(identity, chosen) if identity and chosen else None
    return SetupOut(
        source=ssh.validate_source(chosen) if chosen else None,
        default_source=default,
        script=script,
        helper=ssh.helper_script(),
        token=(ssh.setup_token(_store(request), identity, chosen) if identity and chosen else None),
        script_sha256=(hashlib.sha256(script.encode()).hexdigest() if script is not None else None),
    )


@router.get("/ssh/setup.sh", response_class=Response)
async def setup_download(
    db: Db,
    request: Request,
    source: Annotated[str, Query(max_length=50)],
    token: Annotated[str, Query(min_length=64, max_length=64)],
) -> Response:
    """Setup-Skript für den Ein-Befehl-Aufruf auf einem Zielsystem.

    Ohne Anmeldung erreichbar, aber nur mit einem Token, das aus dem Schlüssel und der
    Quelladresse abgeleitet ist. Das Skript enthält nur den öffentlichen Schlüssel.
    Die Integrität prüft das Zielsystem über den im Befehl angegebenen SHA-256-Wert.
    """
    identity = await ssh.get_identity(db)
    try:
        valid = identity is not None and ssh.setup_token_valid(
            _store(request), identity, source, token
        )
    except ValidationFailed:
        valid = False
    if identity is None or not valid:
        raise NotFoundError("Nicht gefunden.")
    return Response(
        content=ssh.setup_script(identity, source),
        media_type="text/x-shellscript; charset=utf-8",
        headers={"Cache-Control": "no-store"},
    )


# ------------------------------------------------------------------ Ziele


@router.get("/ssh/targets", response_model=list[TargetOut])
async def list_targets(_: UserPrincipal, db: Db) -> list[TargetOut]:
    return [TargetOut.of(a, t, p) for a, t, p in await ssh.list_targets(db)]


@router.post("/ssh/targets/enable", response_model=list[TargetOut])
async def enable_targets(body: EnableIn, principal: AdminPrincipal, db: Db) -> list[TargetOut]:
    ids = list(dict.fromkeys(body.asset_ids))
    await ssh.set_enabled(db, ids, body.enabled, principal.user)
    return [TargetOut.of(a, t, p) for a, t, p in await ssh.list_targets(db) if a.id in set(ids)]


@router.get("/assets/{asset_id}/ssh", response_model=TargetOut)
async def asset_target(asset_id: uuid.UUID, _: UserPrincipal, db: Db) -> TargetOut:
    return await _target_out(db, asset_id)


@router.patch("/ssh/targets/{asset_id}", response_model=TargetOut)
async def update_target(
    asset_id: uuid.UUID,
    body: TargetUpdateIn,
    principal: AdminPrincipal,
    db: Db,
    response: Response,
    if_match: Annotated[str | None, Header()] = None,
) -> TargetOut:
    expected = parse_if_match(if_match)
    target = await ssh.get_target(db, asset_id, for_update=True)
    data = body.model_dump(exclude_unset=True)
    for key in ("port", "username"):
        if key in data and data[key] is None:
            raise ValidationFailed(f"Das Feld {key} darf nicht leer sein.")
    if "address" in data and not data["address"]:
        data["address"] = None
    updated = await ssh.update_target(
        db, target, data, expected_version=expected, actor=principal.user
    )
    response.headers["ETag"] = f'"{updated.version}"'
    return await _target_out(db, asset_id)


@router.post("/ssh/targets/{asset_id}/confirm-hostkey", response_model=TargetOut)
async def confirm_host_key(
    asset_id: uuid.UUID, body: ConfirmIn, principal: AdminPrincipal, db: Db
) -> TargetOut:
    target = await ssh.get_target(db, asset_id, for_update=True)
    await ssh.confirm_host_key(db, target, body.fingerprint, principal.user)
    return await _target_out(db, asset_id)


@router.post("/ssh/hostkeys/confirm", response_model=list[BulkResult])
async def confirm_host_keys(
    body: BulkConfirmIn, principal: AdminPrincipal, db: Db
) -> list[BulkResult]:
    results = []
    for item in body.items:
        try:
            async with db.begin_nested():
                target = await ssh.get_target(db, item.asset_id, for_update=True)
                await ssh.confirm_host_key(db, target, item.fingerprint, principal.user)
            results.append(BulkResult(asset_id=item.asset_id, ok=True))
        except Exception as exc:
            detail = getattr(exc, "detail", None)
            if detail is None:
                raise
            results.append(BulkResult(asset_id=item.asset_id, ok=False, error=detail))
    return results


@router.post("/ssh/targets/{asset_id}/forget-hostkey", response_model=TargetOut)
async def forget_host_key(asset_id: uuid.UUID, principal: AdminPrincipal, db: Db) -> TargetOut:
    target = await ssh.get_target(db, asset_id, for_update=True)
    await ssh.forget_host_key(db, target, principal.user)
    return await _target_out(db, asset_id)


@router.post(
    "/ssh/targets/{asset_id}/run", response_model=JobRef, status_code=status.HTTP_202_ACCEPTED
)
async def run_target(asset_id: uuid.UUID, principal: AdminPrincipal, db: Db) -> JobRef:
    job = await ssh.run_now(db, await ssh.get_target(db, asset_id), principal.user)
    return JobRef(job_id=job.id)


@router.post("/ssh/run-all", status_code=status.HTTP_202_ACCEPTED)
async def run_all(principal: AdminPrincipal, db: Db) -> dict[str, int]:
    return {"enqueued": await ssh.enqueue_all(db, principal.user)}


@router.get("/ssh/settings", response_model=SettingsOut)
async def get_settings(_: UserPrincipal, db: Db) -> SettingsOut:
    schedule = await ssh.get_schedule(db)
    return SettingsOut(
        interval_minutes=schedule.interval_seconds // 60 if schedule.enabled else 0,
        last_enqueued_at=schedule.last_enqueued_at,
    )


@router.patch("/ssh/settings", response_model=SettingsOut)
async def update_settings(body: SettingsIn, principal: AdminPrincipal, db: Db) -> SettingsOut:
    schedule = await ssh.set_interval(db, body.interval_minutes, principal.user)
    return SettingsOut(
        interval_minutes=schedule.interval_seconds // 60 if schedule.enabled else 0,
        last_enqueued_at=schedule.last_enqueued_at,
    )


# ------------------------------------------------------------------ Pakete


@router.get("/assets/{asset_id}/packages", response_model=list[PackageOut])
async def packages(
    asset_id: uuid.UUID,
    _: UserPrincipal,
    db: Db,
    q: Annotated[str | None, Query(max_length=100)] = None,
    upgradable: bool = False,
) -> list[PackageOut]:
    rows = await ssh.list_packages(db, asset_id, q=q.strip() if q else None, upgradable=upgradable)
    return [PackageOut.of(p) for p in rows]
