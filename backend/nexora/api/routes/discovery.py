"""Discovery: Quellen (Proxmox VE, PBS), Zertifikatsprüfung, Freigabeliste."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Header, Query, Request, Response, status
from pydantic import BaseModel, Field, StringConstraints, model_validator

from nexora.api.deps import AdminPrincipal, Client, Db, UserPrincipal, parse_if_match
from nexora.api.schemas import Input
from nexora.api.schemas_inventory import AssetRef
from nexora.core.config import Settings
from nexora.core.errors import ValidationFailed
from nexora.db.models import (
    Asset,
    CandidateStatus,
    DiscoveryCandidate,
    DiscoverySource,
    RunStatus,
    SourceKind,
    TlsMode,
)
from nexora.discovery.http import DiscoveryError, probe_certificate
from nexora.services import discovery
from nexora.services.secrets import SecretStore

router = APIRouter(prefix="/discovery", tags=["discovery"])

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
Url = Annotated[str, StringConstraints(strip_whitespace=True, min_length=8, max_length=300)]
TokenId = Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=200)]
TokenSecret = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
Fingerprint = Annotated[str, StringConstraints(strip_whitespace=True, max_length=110)]


def _store(request: Request) -> SecretStore:
    store: SecretStore = request.app.state.secret_store
    return store


# ------------------------------------------------------------------ Schemata


class SourceIn(Input):
    name: Name
    kind: SourceKind
    base_url: Url
    token_id: TokenId
    token_secret: TokenSecret
    tls_mode: TlsMode
    tls_fingerprint: Fingerprint | None = None
    enabled: bool = True
    interval_minutes: int = Field(default=15, ge=0, le=10080)
    auto_accept: bool = False

    @model_validator(mode="after")
    def _fingerprint(self) -> SourceIn:
        if self.tls_mode == TlsMode.PINNED and not self.tls_fingerprint:
            raise ValueError("Für ein festgelegtes Zertifikat ist der Fingerabdruck nötig.")
        return self


class SourceUpdateIn(Input):
    name: Name | None = None
    base_url: Url | None = None
    token_id: TokenId | None = None
    # Leer lassen = bisheriges Geheimnis behalten
    token_secret: TokenSecret | None = None
    tls_mode: TlsMode | None = None
    tls_fingerprint: Fingerprint | None = None
    enabled: bool | None = None
    interval_minutes: int | None = Field(default=None, ge=0, le=10080)
    auto_accept: bool | None = None


class SourceOut(BaseModel):
    id: uuid.UUID
    name: str
    kind: SourceKind
    base_url: str
    token_id: str
    tls_mode: TlsMode
    tls_fingerprint: str | None
    enabled: bool
    interval_minutes: int
    auto_accept: bool
    last_run_at: datetime | None
    last_status: RunStatus | None
    last_message: str | None
    last_summary: dict[str, Any] | None
    pending_candidates: int = 0
    version: int

    @classmethod
    def of(cls, source: DiscoverySource, pending: int = 0) -> SourceOut:
        return cls(
            id=source.id,
            name=source.name,
            kind=source.kind,
            base_url=source.base_url,
            token_id=source.token_id,
            tls_mode=source.tls_mode,
            tls_fingerprint=source.tls_fingerprint,
            enabled=source.enabled,
            interval_minutes=source.interval_minutes,
            auto_accept=source.auto_accept,
            last_run_at=source.last_run_at,
            last_status=source.last_status,
            last_message=source.last_message,
            last_summary=source.last_summary,
            pending_candidates=pending,
            version=source.version,
        )


class ProbeIn(Input):
    kind: SourceKind
    base_url: Url


class ProbeOut(BaseModel):
    base_url: str
    fingerprint: str
    subject: str
    issuer: str
    not_before: datetime
    not_after: datetime
    self_signed: bool
    trusted_by_system: bool
    system_error: str | None


class JobRef(BaseModel):
    job_id: uuid.UUID


class CandidateOut(BaseModel):
    id: uuid.UUID
    source_id: uuid.UUID
    source_name: str
    external_key: str
    asset_type: str
    name: str
    status: CandidateStatus
    hostname: str | None
    addresses: list[str]
    macs: list[str]
    facts: dict[str, Any]
    suggested_asset: AssetRef | None
    suggestion_reason: str | None
    first_seen_at: datetime
    last_seen_at: datetime

    @classmethod
    def of(
        cls, candidate: DiscoveryCandidate, source_name: str, asset: Asset | None
    ) -> CandidateOut:
        obs = candidate.observation
        interfaces = obs.get("interfaces") or []
        return cls(
            id=candidate.id,
            source_id=candidate.source_id,
            source_name=source_name,
            external_key=candidate.external_key,
            asset_type=candidate.asset_type,
            name=candidate.name,
            status=candidate.status,
            hostname=obs.get("hostname"),
            addresses=[a for i in interfaces for a in i.get("addresses") or []],
            macs=[i["mac"] for i in interfaces if i.get("mac")],
            facts=obs.get("facts") or {},
            suggested_asset=(
                AssetRef(id=asset.id, name=asset.name, asset_type=asset.asset_type)
                if asset
                else None
            ),
            suggestion_reason=candidate.suggestion_reason if asset else None,
            first_seen_at=candidate.first_seen_at,
            last_seen_at=candidate.last_seen_at,
        )


class LinkIn(Input):
    asset_id: uuid.UUID


class BulkIn(Input):
    action: Literal["accept", "ignore"]
    ids: list[uuid.UUID] = Field(min_length=1, max_length=500)


class BulkResultOut(BaseModel):
    id: uuid.UUID
    name: str | None = None
    ok: bool
    asset_id: uuid.UUID | None = None
    error: str | None = None


def _asset_ref(asset: Asset) -> AssetRef:
    return AssetRef(id=asset.id, name=asset.name, asset_type=asset.asset_type)


async def _source_out(db: Db, source: DiscoverySource) -> SourceOut:
    pending = len(
        [
            c
            for c, _, _ in await discovery.list_candidates(db, CandidateStatus.PENDING)
            if c.source_id == source.id
        ]
    )
    return SourceOut.of(source, pending)


# ------------------------------------------------------------------ Quellen


@router.get("/sources", response_model=list[SourceOut])
async def list_sources(_: UserPrincipal, db: Db) -> list[SourceOut]:
    pending: dict[uuid.UUID, int] = {}
    for candidate, _name, _asset in await discovery.list_candidates(db, CandidateStatus.PENDING):
        pending[candidate.source_id] = pending.get(candidate.source_id, 0) + 1
    return [SourceOut.of(s, pending.get(s.id, 0)) for s in await discovery.list_sources(db)]


@router.post("/probe", response_model=ProbeOut)
async def probe(body: ProbeIn, _: AdminPrincipal, request: Request) -> ProbeOut:
    """Liest das Zertifikat einer Quelle zur Bestätigung (ohne Zugangsdaten zu senden)."""
    settings: Settings = request.app.state.settings
    normalized = discovery.validate_settings({"base_url": body.base_url}, body.kind)["base_url"]
    try:
        info = await probe_certificate(
            normalized,
            default_port=discovery.default_port(body.kind),
            limit=settings.discovery.request_timeout_seconds,
            allow_loopback=settings.discovery.allow_loopback,
        )
    except DiscoveryError as exc:
        raise ValidationFailed(str(exc)) from None
    return ProbeOut(base_url=normalized, **info.__dict__)


@router.post("/sources", response_model=SourceOut, status_code=status.HTTP_201_CREATED)
async def create_source(
    body: SourceIn, principal: AdminPrincipal, db: Db, request: Request, client: Client
) -> SourceOut:
    source = await discovery.create_source(
        db, body.model_dump(), _store(request), principal.user, ip=client.ip
    )
    return SourceOut.of(source)


@router.get("/sources/{source_id}", response_model=SourceOut)
async def get_source(source_id: uuid.UUID, _: UserPrincipal, db: Db) -> SourceOut:
    return await _source_out(db, await discovery.get_source(db, source_id))


@router.patch("/sources/{source_id}", response_model=SourceOut)
async def update_source(
    source_id: uuid.UUID,
    body: SourceUpdateIn,
    principal: AdminPrincipal,
    db: Db,
    request: Request,
    response: Response,
    client: Client,
    if_match: Annotated[str | None, Header()] = None,
) -> SourceOut:
    expected = parse_if_match(if_match)
    source = await discovery.get_source(db, source_id, for_update=True)
    data = body.model_dump(exclude_unset=True)
    for key in (
        "name",
        "base_url",
        "token_id",
        "tls_mode",
        "enabled",
        "interval_minutes",
        "auto_accept",
    ):
        if key in data and data[key] is None:
            raise ValidationFailed(f"Das Feld {key} darf nicht leer sein.")
    updated = await discovery.update_source(
        db,
        source,
        data,
        _store(request),
        expected_version=expected,
        actor=principal.user,
        ip=client.ip,
    )
    response.headers["ETag"] = f'"{updated.version}"'
    return await _source_out(db, updated)


@router.delete("/sources/{source_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_source(
    source_id: uuid.UUID, principal: AdminPrincipal, db: Db, request: Request, client: Client
) -> Response:
    source = await discovery.get_source(db, source_id, for_update=True)
    await discovery.delete_source(db, source, _store(request), principal.user, ip=client.ip)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/sources/{source_id}/run", response_model=JobRef, status_code=status.HTTP_202_ACCEPTED
)
async def run_source(source_id: uuid.UUID, principal: AdminPrincipal, db: Db) -> JobRef:
    job = await discovery.run_now(db, await discovery.get_source(db, source_id), principal.user)
    return JobRef(job_id=job.id)


class RunAllOut(BaseModel):
    job_ids: list[uuid.UUID]
    skipped: int


@router.post("/run-all", response_model=RunAllOut, status_code=status.HTTP_202_ACCEPTED)
async def run_all(principal: AdminPrincipal, db: Db) -> RunAllOut:
    """Alle aktiven Quellen jetzt abfragen (bereits laufende werden übersprungen)."""
    jobs, skipped = await discovery.run_all(db, principal.user)
    return RunAllOut(job_ids=[j.id for j in jobs], skipped=skipped)


# ------------------------------------------------------------------ Freigabeliste


@router.get("/candidates", response_model=list[CandidateOut])
async def list_candidates(
    _: UserPrincipal,
    db: Db,
    state: Annotated[Literal["pending", "ignored", "all"], Query(alias="status")] = "pending",
) -> list[CandidateOut]:
    wanted = None if state == "all" else CandidateStatus(state)
    return [CandidateOut.of(c, n, a) for c, n, a in await discovery.list_candidates(db, wanted)]


@router.post("/candidates/bulk", response_model=list[BulkResultOut])
async def bulk_candidates(body: BulkIn, principal: AdminPrincipal, db: Db) -> list[BulkResultOut]:
    ids = list(dict.fromkeys(body.ids))
    results = await discovery.bulk(db, ids, body.action, principal.user)
    return [BulkResultOut.model_validate(r) for r in results]


@router.post("/candidates/{candidate_id}/accept", response_model=AssetRef)
async def accept_candidate(candidate_id: uuid.UUID, principal: AdminPrincipal, db: Db) -> AssetRef:
    candidate = await discovery.get_candidate(db, candidate_id)
    return _asset_ref(await discovery.accept(db, candidate, principal.user))


@router.post("/candidates/{candidate_id}/link", response_model=AssetRef)
async def link_candidate(
    candidate_id: uuid.UUID, body: LinkIn, principal: AdminPrincipal, db: Db
) -> AssetRef:
    candidate = await discovery.get_candidate(db, candidate_id)
    return _asset_ref(await discovery.link(db, candidate, body.asset_id, principal.user))


async def _set_ignored(db: Db, candidate_id: uuid.UUID, ignored: bool) -> CandidateOut:
    candidate = await discovery.set_ignored(
        db, await discovery.get_candidate(db, candidate_id), ignored
    )
    source = await discovery.get_source(db, candidate.source_id)
    asset = (
        await db.get(Asset, candidate.suggested_asset_id) if candidate.suggested_asset_id else None
    )
    return CandidateOut.of(candidate, source.name, asset)


@router.post("/candidates/{candidate_id}/ignore", response_model=CandidateOut)
async def ignore_candidate(candidate_id: uuid.UUID, _: AdminPrincipal, db: Db) -> CandidateOut:
    return await _set_ignored(db, candidate_id, True)


@router.post("/candidates/{candidate_id}/restore", response_model=CandidateOut)
async def restore_candidate(candidate_id: uuid.UUID, _: AdminPrincipal, db: Db) -> CandidateOut:
    return await _set_ignored(db, candidate_id, False)
