"""SNMP: Profile, Geräte hinzufügen, Ziele, Vorschläge aus LLDP, Verbindungen."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Header, Request, Response, status
from pydantic import BaseModel, Field, StringConstraints

from nexora.api.deps import AdminPrincipal, Client, Db, UserPrincipal, parse_if_match
from nexora.api.schemas import Input
from nexora.api.schemas_inventory import AssetRef
from nexora.core.config import Settings
from nexora.core.errors import ValidationFailed
from nexora.db.models import Asset, AssetType, SnmpProfile, SnmpTarget
from nexora.services import snmp
from nexora.services.secrets import SecretStore
from nexora.snmp.client import SnmpClient, SnmpError
from nexora.snmp.collector import identify

router = APIRouter(tags=["snmp"])

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
Secret = Annotated[str, StringConstraints(min_length=1, max_length=128)]
Address = Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=45)]
Auth = Literal["SHA", "SHA-256", "SHA-512", "MD5"]
Priv = Literal["AES", "AES-256", "DES"]


class ProfileIn(Input):
    name: Name
    snmp_version: Literal["1", "2c", "3"]
    community: Secret | None = None
    username: Annotated[str, StringConstraints(max_length=64)] | None = None
    auth_protocol: Auth | None = None
    auth_key: Secret | None = None
    priv_protocol: Priv | None = None
    priv_key: Secret | None = None


class ProfileUpdateIn(Input):
    name: Name | None = None
    snmp_version: Literal["1", "2c", "3"] | None = None
    community: Secret | None = None
    username: Annotated[str, StringConstraints(max_length=64)] | None = None
    auth_protocol: Auth | None = None
    auth_key: Secret | None = None
    priv_protocol: Priv | None = None
    priv_key: Secret | None = None


class ProfileOut(BaseModel):
    id: uuid.UUID
    name: str
    snmp_version: str
    username: str | None
    auth_protocol: str | None
    priv_protocol: str | None
    used_by: int
    version: int

    @classmethod
    def of(cls, p: SnmpProfile, used_by: int = 0) -> ProfileOut:
        return cls(
            id=p.id,
            name=p.name,
            snmp_version=p.snmp_version,
            username=p.username,
            auth_protocol=p.auth_protocol,
            priv_protocol=p.priv_protocol,
            used_by=used_by,
            version=p.version,
        )


class ProbeIn(Input):
    address: Address
    port: int = Field(default=161, ge=1, le=65535)
    profile_id: uuid.UUID


class ProbeOut(BaseModel):
    sys_name: str | None
    sys_descr: str | None
    sys_object_id: str | None
    suggested_type: AssetType


class DeviceIn(ProbeIn):
    name: Name
    asset_type: AssetType


class TargetOut(BaseModel):
    asset: AssetRef
    enabled: bool
    configured: bool
    profile_id: uuid.UUID | None
    address: str | None
    effective_address: str | None
    port: int
    read_fdb: bool
    last_run_at: datetime | None
    last_status: str | None
    last_message: str | None
    version: int

    @classmethod
    def of(cls, asset: Asset, target: SnmpTarget | None, primary: str | None) -> TargetOut:
        address = str(target.address).split("/")[0] if target and target.address else None
        return cls(
            asset=AssetRef(id=asset.id, name=asset.name, asset_type=asset.asset_type),
            enabled=bool(target and target.enabled),
            configured=target is not None,
            profile_id=target.profile_id if target else None,
            address=address,
            effective_address=address or primary,
            port=target.port if target else 161,
            read_fdb=target.read_fdb if target else True,
            last_run_at=target.last_run_at if target else None,
            last_status=target.last_status if target else None,
            last_message=target.last_message if target else None,
            version=target.version if target else 0,
        )


class EnableIn(Input):
    asset_ids: list[uuid.UUID] = Field(min_length=1, max_length=500)
    enabled: bool
    profile_id: uuid.UUID | None = None


class TargetUpdateIn(Input):
    profile_id: uuid.UUID | None = None
    address: Annotated[str, StringConstraints(strip_whitespace=True, max_length=45)] | None = None
    port: int | None = Field(default=None, ge=1, le=65535)
    read_fdb: bool | None = None


class JobRef(BaseModel):
    job_id: uuid.UUID


class SettingsOut(BaseModel):
    interval_minutes: int
    last_enqueued_at: datetime | None


class SettingsIn(Input):
    interval_minutes: int = Field(ge=0, le=10080)


class SeenAt(BaseModel):
    asset_id: uuid.UUID
    asset_name: str
    port: str


class SuggestionOut(BaseModel):
    address: str
    name: str | None
    description: str | None
    mac: str | None
    seen_at: list[SeenAt]


class LinkOut(BaseModel):
    direction: Literal["local", "remote"]
    kind: Literal["lldp", "fdb"]
    port: str | None
    peer_asset_id: uuid.UUID | None
    peer_name: str | None
    peer_port: str | None
    vlan_id: int | None
    last_seen_at: datetime


def _store(request: Request) -> SecretStore:
    store: SecretStore = request.app.state.secret_store
    return store


def _settings(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    return settings


async def _target_out(db: Db, asset_id: uuid.UUID) -> TargetOut:
    asset = await db.get(Asset, asset_id)
    if asset is None:
        raise ValidationFailed("Das Asset gibt es nicht.")
    target = await db.get(SnmpTarget, asset_id)
    return TargetOut.of(asset, target, await snmp.primary_address(db, asset_id))


# ------------------------------------------------------------------ Profile


@router.get("/snmp/profiles", response_model=list[ProfileOut])
async def list_profiles(_: UserPrincipal, db: Db) -> list[ProfileOut]:
    return [ProfileOut.of(p, n) for p, n in await snmp.list_profiles(db)]


@router.post("/snmp/profiles", response_model=ProfileOut, status_code=status.HTTP_201_CREATED)
async def create_profile(
    body: ProfileIn, principal: AdminPrincipal, db: Db, request: Request
) -> ProfileOut:
    profile = await snmp.create_profile(db, body.model_dump(), _store(request), principal.user)
    return ProfileOut.of(profile)


@router.patch("/snmp/profiles/{profile_id}", response_model=ProfileOut)
async def update_profile(
    profile_id: uuid.UUID,
    body: ProfileUpdateIn,
    principal: AdminPrincipal,
    db: Db,
    request: Request,
    if_match: Annotated[str | None, Header()] = None,
) -> ProfileOut:
    expected = parse_if_match(if_match)
    profile = await snmp.get_profile(db, profile_id)
    data = {k: v for k, v in body.model_dump(exclude_unset=True).items()}
    if data.get("name") is None:
        data.pop("name", None)
    if data.get("snmp_version") is None:
        data.pop("snmp_version", None)
    updated = await snmp.update_profile(
        db, profile, data, _store(request), expected_version=expected, actor=principal.user
    )
    used = dict((p.id, n) for p, n in await snmp.list_profiles(db))
    return ProfileOut.of(updated, used.get(updated.id, 0))


@router.delete("/snmp/profiles/{profile_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_profile(
    profile_id: uuid.UUID, principal: AdminPrincipal, db: Db, request: Request
) -> Response:
    await snmp.delete_profile(
        db, await snmp.get_profile(db, profile_id), _store(request), principal.user
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# ------------------------------------------------------------------ Geräte


async def _probe(db: Db, request: Request, body: ProbeIn) -> dict[str, Any]:
    settings = _settings(request)
    profile = await snmp.get_profile(db, body.profile_id)
    credentials = await snmp.credentials(db, profile, _store(request))
    try:
        client = SnmpClient(
            body.address,
            body.port,
            credentials,
            timeout=settings.snmp.timeout_seconds,
            retries=settings.snmp.retries,
            allow_loopback=settings.discovery.allow_loopback,
        )
    except (SnmpError, ValueError) as exc:
        raise ValidationFailed(str(exc)) from None
    try:
        return await identify(client)
    except SnmpError as exc:
        raise ValidationFailed(str(exc)) from None
    finally:
        client.close()


@router.post("/snmp/probe", response_model=ProbeOut)
async def probe(body: ProbeIn, _: AdminPrincipal, db: Db, request: Request) -> ProbeOut:
    return ProbeOut.model_validate(await _probe(db, request, body))


@router.post("/snmp/devices", response_model=AssetRef, status_code=status.HTTP_201_CREATED)
async def add_device(
    body: DeviceIn, principal: AdminPrincipal, db: Db, request: Request, client: Client
) -> AssetRef:
    # Erst prüfen, ob das Gerät mit diesen Zugangsdaten antwortet
    await _probe(db, request, body)
    asset = await snmp.add_device(
        db,
        name=body.name,
        asset_type=body.asset_type,
        address=body.address,
        port=body.port,
        profile_id=body.profile_id,
        actor=principal.user,
    )
    target = await snmp.get_target(db, asset.id)
    await snmp.run_now(db, target, principal.user)
    return AssetRef(id=asset.id, name=asset.name, asset_type=asset.asset_type)


@router.get("/snmp/targets", response_model=list[TargetOut])
async def list_targets(_: UserPrincipal, db: Db) -> list[TargetOut]:
    return [TargetOut.of(a, t, p) for a, t, p in await snmp.list_targets(db)]


@router.post("/snmp/targets/enable", response_model=list[TargetOut])
async def enable_targets(body: EnableIn, principal: AdminPrincipal, db: Db) -> list[TargetOut]:
    ids = list(dict.fromkeys(body.asset_ids))
    await snmp.set_enabled(db, ids, body.enabled, body.profile_id, principal.user)
    return [await _target_out(db, i) for i in ids]


@router.get("/assets/{asset_id}/snmp", response_model=TargetOut)
async def asset_target(asset_id: uuid.UUID, _: UserPrincipal, db: Db) -> TargetOut:
    return await _target_out(db, asset_id)


@router.patch("/snmp/targets/{asset_id}", response_model=TargetOut)
async def update_target(
    asset_id: uuid.UUID,
    body: TargetUpdateIn,
    principal: AdminPrincipal,
    db: Db,
    if_match: Annotated[str | None, Header()] = None,
) -> TargetOut:
    expected = parse_if_match(if_match)
    target = await snmp.get_target(db, asset_id, for_update=True)
    data = body.model_dump(exclude_unset=True)
    for key in ("profile_id", "port", "read_fdb"):
        if key in data and data[key] is None:
            raise ValidationFailed(f"Das Feld {key} darf nicht leer sein.")
    if "address" in data and not data["address"]:
        data["address"] = None
    await snmp.update_target(db, target, data, expected_version=expected, actor=principal.user)
    return await _target_out(db, asset_id)


@router.post(
    "/snmp/targets/{asset_id}/run", response_model=JobRef, status_code=status.HTTP_202_ACCEPTED
)
async def run_target(asset_id: uuid.UUID, principal: AdminPrincipal, db: Db) -> JobRef:
    job = await snmp.run_now(db, await snmp.get_target(db, asset_id), principal.user)
    return JobRef(job_id=job.id)


@router.post("/snmp/run-all", status_code=status.HTTP_202_ACCEPTED)
async def run_all(principal: AdminPrincipal, db: Db) -> dict[str, int]:
    return {"enqueued": await snmp.enqueue_all(db, principal.user)}


@router.get("/snmp/settings", response_model=SettingsOut)
async def get_settings(_: UserPrincipal, db: Db) -> SettingsOut:
    schedule = await snmp.get_schedule(db)
    return SettingsOut(
        interval_minutes=schedule.interval_seconds // 60 if schedule.enabled else 0,
        last_enqueued_at=schedule.last_enqueued_at,
    )


@router.patch("/snmp/settings", response_model=SettingsOut)
async def update_settings(body: SettingsIn, principal: AdminPrincipal, db: Db) -> SettingsOut:
    schedule = await snmp.set_interval(db, body.interval_minutes, principal.user)
    return SettingsOut(
        interval_minutes=schedule.interval_seconds // 60 if schedule.enabled else 0,
        last_enqueued_at=schedule.last_enqueued_at,
    )


@router.get("/snmp/suggestions", response_model=list[SuggestionOut])
async def suggestions(_: UserPrincipal, db: Db) -> list[SuggestionOut]:
    return [SuggestionOut.model_validate(s) for s in await snmp.suggestions(db)]


@router.get("/assets/{asset_id}/links", response_model=list[LinkOut])
async def links(asset_id: uuid.UUID, _: UserPrincipal, db: Db) -> list[LinkOut]:
    return [LinkOut.model_validate(item) for item in await snmp.links_for_asset(db, asset_id)]
