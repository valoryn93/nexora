"""Standorte, Vorlagen und Einträge der frei definierbaren Dokumentation."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Header, Request, Response, status
from pydantic import BaseModel, Field, StringConstraints

from nexora.api.deps import AdminPrincipal, Db, UserPrincipal, parse_if_match
from nexora.api.schemas import Input
from nexora.db.models import DocTemplate, Site
from nexora.knowledge import fields as fdef
from nexora.services import knowledge
from nexora.services.secrets import SecretStore

router = APIRouter(tags=["knowledge"])


def _store(request: Request) -> SecretStore:
    store: SecretStore = request.app.state.secret_store
    return store


Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
Title = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
Short = Annotated[str, StringConstraints(strip_whitespace=True, max_length=300)]
Long = Annotated[str, StringConstraints(max_length=5000)]
Icon = Annotated[str, StringConstraints(pattern=r"^[a-z]{1,30}$")]
SecretValue = Annotated[str, StringConstraints(min_length=1, max_length=fdef.MAX_SECRET)]


# ------------------------------------------------------------------ Standorte


class SiteIn(Input):
    name: Name
    address: Short | None = None
    description: Long | None = None


class SiteUpdateIn(Input):
    name: Name | None = None
    address: Short | None = None
    description: Long | None = None


class SiteOut(BaseModel):
    id: uuid.UUID
    name: str
    address: str | None
    description: str | None
    asset_count: int = 0
    network_count: int = 0
    version: int

    @classmethod
    def of(cls, site: Site, assets: int = 0, networks: int = 0) -> SiteOut:
        return cls(
            id=site.id,
            name=site.name,
            address=site.address,
            description=site.description,
            asset_count=assets,
            network_count=networks,
            version=site.version,
        )


@router.get("/sites", response_model=list[SiteOut])
async def list_sites(_: UserPrincipal, db: Db) -> list[SiteOut]:
    return [SiteOut.of(s, a, n) for s, a, n in await knowledge.list_sites(db)]


@router.post("/sites", response_model=SiteOut, status_code=status.HTTP_201_CREATED)
async def create_site(body: SiteIn, principal: AdminPrincipal, db: Db) -> SiteOut:
    return SiteOut.of(await knowledge.create_site(db, body.model_dump(), principal.user))


@router.patch("/sites/{site_id}", response_model=SiteOut)
async def update_site(
    site_id: uuid.UUID,
    body: SiteUpdateIn,
    principal: AdminPrincipal,
    db: Db,
    if_match: Annotated[str | None, Header()] = None,
) -> SiteOut:
    data = body.model_dump(exclude_unset=True)
    if "name" in data and data["name"] is None:
        data.pop("name")
    site = await knowledge.update_site(
        db,
        await knowledge.get_site(db, site_id, for_update=True),
        data,
        expected_version=parse_if_match(if_match),
        actor=principal.user,
    )
    return SiteOut.of(site)


@router.delete("/sites/{site_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_site(site_id: uuid.UUID, principal: AdminPrincipal, db: Db) -> Response:
    await knowledge.delete_site(db, await knowledge.get_site(db, site_id), principal.user)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# ------------------------------------------------------------------ Vorlagen


class FieldDef(BaseModel):
    key: str
    label: str
    type: str
    required: bool = False
    options: list[str] | None = None
    multiple: bool = False
    expiry: bool = False
    help: str | None = None


class TemplateIn(Input):
    name: Name
    description: Long | None = None
    icon: Icon | None = None
    position: int = Field(default=100, ge=0, le=10000)
    # Die Felddefinitionen prüft nexora.knowledge.fields.parse_fields
    fields: list[dict[str, Any]] = Field(min_length=1, max_length=fdef.MAX_FIELDS)


class TemplateUpdateIn(Input):
    name: Name | None = None
    description: Long | None = None
    icon: Icon | None = None
    position: int | None = Field(default=None, ge=0, le=10000)
    fields: list[dict[str, Any]] | None = Field(default=None, min_length=1, max_length=40)


class TemplateOut(BaseModel):
    id: uuid.UUID
    key: str
    name: str
    description: str | None
    icon: str
    fields: list[FieldDef]
    builtin: bool
    position: int
    record_count: int = 0
    version: int

    @classmethod
    def of(cls, t: DocTemplate, count: int = 0) -> TemplateOut:
        return cls(
            id=t.id,
            key=t.key,
            name=t.name,
            description=t.description,
            icon=t.icon,
            fields=[FieldDef(**f) for f in t.fields],
            builtin=t.builtin,
            position=t.position,
            record_count=count,
            version=t.version,
        )


@router.get("/doc-templates", response_model=list[TemplateOut])
async def list_templates(_: UserPrincipal, db: Db) -> list[TemplateOut]:
    return [TemplateOut.of(t, c) for t, c in await knowledge.list_templates(db)]


@router.post("/doc-templates", response_model=TemplateOut, status_code=status.HTTP_201_CREATED)
async def create_template(body: TemplateIn, principal: AdminPrincipal, db: Db) -> TemplateOut:
    return TemplateOut.of(await knowledge.create_template(db, body.model_dump(), principal.user))


@router.patch("/doc-templates/{template_id}", response_model=TemplateOut)
async def update_template(
    template_id: uuid.UUID,
    body: TemplateUpdateIn,
    principal: AdminPrincipal,
    db: Db,
    request: Request,
    if_match: Annotated[str | None, Header()] = None,
) -> TemplateOut:
    data = {k: v for k, v in body.model_dump(exclude_unset=True).items() if v is not None}
    template = await knowledge.update_template(
        db,
        await knowledge.get_template(db, template_id, for_update=True),
        data,
        expected_version=parse_if_match(if_match),
        actor=principal.user,
        store=_store(request),
    )
    count = next((c for t, c in await knowledge.list_templates(db) if t.id == template.id), 0)
    return TemplateOut.of(template, count)


@router.delete("/doc-templates/{template_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_template(template_id: uuid.UUID, principal: AdminPrincipal, db: Db) -> Response:
    await knowledge.delete_template(
        db, await knowledge.get_template(db, template_id, for_update=True), principal.user
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# ------------------------------------------------------------------ Einträge


class TemplateRef(BaseModel):
    id: uuid.UUID
    key: str
    name: str
    icon: str


class SiteRef(BaseModel):
    id: uuid.UUID
    name: str


class LinkOut(BaseModel):
    kind: str
    name: str


class RecordIn(Input):
    template_id: uuid.UUID
    title: Title
    site_id: uuid.UUID | None = None
    values: dict[str, Any] = Field(default_factory=dict)
    # Werden verschlüsselt gespeichert und nie zurückgegeben
    secrets: dict[str, SecretValue] = Field(default_factory=dict)
    pinned: bool = False


class RecordUpdateIn(Input):
    title: Title | None = None
    site_id: uuid.UUID | None = None
    values: dict[str, Any] | None = None
    # Wert setzt bzw. ersetzt das Geheimnis, null entfernt es
    secrets: dict[str, SecretValue | None] | None = None
    pinned: bool | None = None


class RecordOut(BaseModel):
    id: uuid.UUID
    template: TemplateRef
    title: str
    site: SiteRef | None
    values: dict[str, Any]
    secrets_set: list[str]
    links: dict[str, LinkOut]
    pinned: bool
    updated_at: datetime
    version: int

    @classmethod
    def of(cls, v: knowledge.RecordView) -> RecordOut:
        t = v.template
        return cls(
            id=v.record.id,
            template=TemplateRef(id=t.id, key=t.key, name=t.name, icon=t.icon),
            title=v.record.title,
            site=SiteRef(id=v.site.id, name=v.site.name) if v.site else None,
            values=v.record.values,
            secrets_set=v.secret_keys,
            links={k: LinkOut(**link) for k, link in v.links.items()},
            pinned=v.record.pinned,
            updated_at=v.record.updated_at,
            version=v.record.version,
        )


@router.get("/doc-records", response_model=list[RecordOut])
async def list_records(
    _: UserPrincipal,
    db: Db,
    template_id: uuid.UUID | None = None,
    site_id: uuid.UUID | None = None,
    asset_id: uuid.UUID | None = None,
    pinned: bool | None = None,
    q: Annotated[str | None, StringConstraints(max_length=100)] = None,
) -> list[RecordOut]:
    flt = knowledge.RecordFilter(
        template_id=template_id, site_id=site_id, pinned=pinned, q=q or None, asset_id=asset_id
    )
    return [RecordOut.of(v) for v in await knowledge.list_records(db, flt)]


@router.get("/doc-records/{record_id}", response_model=RecordOut)
async def get_record(record_id: uuid.UUID, _: UserPrincipal, db: Db) -> RecordOut:
    return RecordOut.of(await knowledge.view(db, await knowledge.get_record(db, record_id)))


@router.post("/doc-records", response_model=RecordOut, status_code=status.HTTP_201_CREATED)
async def create_record(
    body: RecordIn, principal: AdminPrincipal, db: Db, request: Request
) -> RecordOut:
    record = await knowledge.create_record(db, body.model_dump(), principal.user, _store(request))
    return RecordOut.of(await knowledge.view(db, record))


@router.patch("/doc-records/{record_id}", response_model=RecordOut)
async def update_record(
    record_id: uuid.UUID,
    body: RecordUpdateIn,
    principal: AdminPrincipal,
    db: Db,
    request: Request,
    if_match: Annotated[str | None, Header()] = None,
) -> RecordOut:
    data = body.model_dump(exclude_unset=True)
    for key in ("title", "pinned"):
        if key in data and data[key] is None:
            data.pop(key)
    record = await knowledge.update_record(
        db,
        await knowledge.get_record(db, record_id, for_update=True),
        data,
        expected_version=parse_if_match(if_match),
        actor=principal.user,
        store=_store(request),
    )
    return RecordOut.of(await knowledge.view(db, record))


@router.delete("/doc-records/{record_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_record(
    record_id: uuid.UUID, principal: AdminPrincipal, db: Db, request: Request
) -> Response:
    await knowledge.delete_record(
        db,
        await knowledge.get_record(db, record_id, for_update=True),
        principal.user,
        _store(request),
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


class SecretOut(BaseModel):
    value: str


@router.post("/doc-records/{record_id}/secrets/{field_key}/reveal", response_model=SecretOut)
async def reveal_secret(
    record_id: uuid.UUID,
    field_key: Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_]{0,39}$")],
    principal: UserPrincipal,
    db: Db,
    request: Request,
    response: Response,
) -> SecretOut:
    """Geheimnis für die Zwischenablage (nur mit dem Recht „Passwörter abrufen“)."""
    value = await knowledge.reveal_secret(
        db, await knowledge.get_record(db, record_id), field_key, principal.user, _store(request)
    )
    response.headers["Cache-Control"] = "no-store"
    return SecretOut(value=value)


@router.post("/doc-records/{record_id}/wifi-qr")
async def wifi_qr(
    record_id: uuid.UUID, principal: UserPrincipal, db: Db, request: Request
) -> Response:
    """QR-Code zum Verbinden mit dem WLAN (enthält das Kennwort, daher nur mit Recht)."""
    svg = await knowledge.wifi_qr(
        db, await knowledge.get_record(db, record_id), principal.user, _store(request)
    )
    return Response(content=svg, media_type="image/svg+xml", headers={"Cache-Control": "no-store"})
