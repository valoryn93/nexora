"""Dokumentation je Asset, Dienstverzeichnis, Zugangsreferenzen und Hinweise."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Header, Request, Response, status
from pydantic import BaseModel, Field, StringConstraints

from nexora.api.deps import AdminPrincipal, Db, UserPrincipal, parse_if_match
from nexora.api.schemas import Input
from nexora.db.models import AccessRef, Asset, Service
from nexora.services import docs, warnings
from nexora.services.secrets import SecretStore

router = APIRouter(tags=["docs"])


def _store(request: Request) -> SecretStore:
    store: SecretStore = request.app.state.secret_store
    return store


Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
Url = Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)]
Short = Annotated[str, StringConstraints(strip_whitespace=True, max_length=200)]
Long = Annotated[str, StringConstraints(max_length=5000)]


class AssetLink(BaseModel):
    id: uuid.UUID
    name: str
    asset_type: str


# ------------------------------------------------------------------ Dokumentation


class DocIn(Input):
    content: Annotated[str, StringConstraints(max_length=docs.MAX_DOC_LENGTH)]


class DocOut(BaseModel):
    content: str
    updated_at: datetime | None
    version: int


@router.get("/assets/{asset_id}/doc", response_model=DocOut)
async def get_doc(asset_id: uuid.UUID, _: UserPrincipal, db: Db, response: Response) -> DocOut:
    doc = await docs.get_doc(db, asset_id)
    version = doc.version if doc else 0
    response.headers["ETag"] = f'"{version}"'
    return DocOut(
        content=doc.content if doc else "",
        updated_at=doc.updated_at if doc else None,
        version=version,
    )


@router.put("/assets/{asset_id}/doc", response_model=DocOut)
async def save_doc(
    asset_id: uuid.UUID,
    body: DocIn,
    principal: AdminPrincipal,
    db: Db,
    response: Response,
    if_match: Annotated[str | None, Header()] = None,
) -> DocOut:
    doc = await docs.save_doc(
        db,
        asset_id,
        body.content,
        expected_version=parse_if_match(if_match),
        actor=principal.user,
    )
    response.headers["ETag"] = f'"{doc.version}"'
    return DocOut(content=doc.content, updated_at=doc.updated_at, version=doc.version)


# ------------------------------------------------------------------ Dienste


class ServiceIn(Input):
    asset_id: uuid.UUID
    name: Name
    url: Url | None = None
    port: int | None = Field(default=None, ge=1, le=65535)
    protocol: Literal["tcp", "udp", "http", "https"] | None = None
    description: Long | None = None


class ServiceUpdateIn(Input):
    name: Name | None = None
    url: Url | None = None
    port: int | None = Field(default=None, ge=1, le=65535)
    protocol: Literal["tcp", "udp", "http", "https"] | None = None
    description: Long | None = None


class ServiceOut(BaseModel):
    id: uuid.UUID
    asset: AssetLink
    name: str
    url: str | None
    port: int | None
    protocol: str | None
    description: str | None
    version: int

    @classmethod
    def of(cls, service: Service, asset: Asset) -> ServiceOut:
        return cls(
            id=service.id,
            asset=AssetLink(id=asset.id, name=asset.name, asset_type=asset.asset_type.value),
            name=service.name,
            url=service.url,
            port=service.port,
            protocol=service.protocol,
            description=service.description,
            version=service.version,
        )


async def _service_out(db: Db, service: Service) -> ServiceOut:
    asset = await db.get(Asset, service.asset_id)
    assert asset is not None  # noqa: S101 - Fremdschlüssel
    return ServiceOut.of(service, asset)


@router.get("/services", response_model=list[ServiceOut])
async def list_services(
    _: UserPrincipal, db: Db, asset_id: uuid.UUID | None = None
) -> list[ServiceOut]:
    return [ServiceOut.of(s, a) for s, a in await docs.list_services(db, asset_id)]


@router.post("/services", response_model=ServiceOut, status_code=status.HTTP_201_CREATED)
async def create_service(body: ServiceIn, principal: AdminPrincipal, db: Db) -> ServiceOut:
    service = await docs.create_service(db, body.model_dump(), principal.user)
    return await _service_out(db, service)


@router.patch("/services/{service_id}", response_model=ServiceOut)
async def update_service(
    service_id: uuid.UUID,
    body: ServiceUpdateIn,
    principal: AdminPrincipal,
    db: Db,
    if_match: Annotated[str | None, Header()] = None,
) -> ServiceOut:
    expected = parse_if_match(if_match)
    service = await docs.update_service(
        db,
        await docs.get_service(db, service_id),
        body.model_dump(exclude_unset=True),
        expected_version=expected,
        actor=principal.user,
    )
    return await _service_out(db, service)


@router.delete("/services/{service_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_service(service_id: uuid.UUID, principal: AdminPrincipal, db: Db) -> Response:
    await docs.delete_service(db, await docs.get_service(db, service_id), principal.user)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# ------------------------------------------------------------------ Zugangsreferenzen


Password = Annotated[str, StringConstraints(min_length=1, max_length=1000)]
Category = Literal["admin", "service", "device", "web", "provider", "other"]


class AccessIn(Input):
    asset_id: uuid.UUID | None = None
    name: Name
    category: Category = "other"
    username: Short | None = None
    url: Url | None = None
    storage_location: Short | None = None
    notes: Long | None = None
    # Wird verschlüsselt gespeichert und nie zurückgegeben
    password: Password | None = None


class AccessUpdateIn(Input):
    asset_id: uuid.UUID | None = None
    name: Name | None = None
    category: Category | None = None
    username: Short | None = None
    url: Url | None = None
    storage_location: Short | None = None
    notes: Long | None = None
    password: Password | None = None
    remove_password: bool = False


class ExtraSecretOut(BaseModel):
    id: uuid.UUID
    label: str


class AccessOut(BaseModel):
    id: uuid.UUID
    asset: AssetLink | None
    name: str
    category: str
    username: str | None
    url: str | None
    storage_location: str | None
    notes: str | None
    has_password: bool
    extra_secrets: list[ExtraSecretOut] = []
    version: int

    @classmethod
    def of(
        cls,
        ref: AccessRef,
        asset: Asset | None,
        extras: list[tuple[uuid.UUID, str]] | None = None,
    ) -> AccessOut:
        return cls(
            id=ref.id,
            asset=AssetLink(id=asset.id, name=asset.name, asset_type=asset.asset_type.value)
            if asset
            else None,
            name=ref.name,
            category=ref.category,
            username=ref.username,
            url=ref.url,
            storage_location=ref.storage_location,
            notes=ref.notes,
            has_password=ref.password_secret_id is not None,
            extra_secrets=[ExtraSecretOut(id=i, label=label) for i, label in extras or []],
            version=ref.version,
        )


async def _access_out(db: Db, ref: AccessRef) -> AccessOut:
    asset = await db.get(Asset, ref.asset_id) if ref.asset_id else None
    extras = await docs.extra_labels(db, [ref.id])
    return AccessOut.of(ref, asset, extras[ref.id])


@router.get("/access-refs", response_model=list[AccessOut])
async def list_access(
    _: UserPrincipal, db: Db, asset_id: uuid.UUID | None = None
) -> list[AccessOut]:
    rows = await docs.list_access(db, asset_id)
    extras = await docs.extra_labels(db, [r.id for r, _ in rows])
    return [AccessOut.of(r, a, extras[r.id]) for r, a in rows]


@router.post("/access-refs", response_model=AccessOut, status_code=status.HTTP_201_CREATED)
async def create_access(
    body: AccessIn, principal: AdminPrincipal, db: Db, request: Request
) -> AccessOut:
    ref = await docs.create_access(db, body.model_dump(), principal.user, _store(request))
    return await _access_out(db, ref)


@router.patch("/access-refs/{ref_id}", response_model=AccessOut)
async def update_access(
    ref_id: uuid.UUID,
    body: AccessUpdateIn,
    principal: AdminPrincipal,
    db: Db,
    request: Request,
    if_match: Annotated[str | None, Header()] = None,
) -> AccessOut:
    expected = parse_if_match(if_match)
    ref = await docs.update_access(
        db,
        await docs.get_access(db, ref_id),
        body.model_dump(exclude_unset=True),
        expected_version=expected,
        actor=principal.user,
        store=_store(request),
    )
    return await _access_out(db, ref)


@router.delete("/access-refs/{ref_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_access(
    ref_id: uuid.UUID, principal: AdminPrincipal, db: Db, request: Request
) -> Response:
    await docs.delete_access(db, await docs.get_access(db, ref_id), principal.user, _store(request))
    return Response(status_code=status.HTTP_204_NO_CONTENT)


class AccessCopyIn(Input):
    asset_ids: list[uuid.UUID] = Field(min_length=1, max_length=200)


class AccessCopyOut(BaseModel):
    created: int


@router.post("/access-refs/{ref_id}/copy", response_model=AccessCopyOut)
async def copy_access(
    ref_id: uuid.UUID, body: AccessCopyIn, principal: AdminPrincipal, db: Db, request: Request
) -> AccessCopyOut:
    """Zugang (samt verschlüsseltem Passwort) bei weiteren Assets anlegen."""
    created = await docs.copy_access(
        db, await docs.get_access(db, ref_id), body.asset_ids, principal.user, _store(request)
    )
    return AccessCopyOut(created=len(created))


class RevealOut(BaseModel):
    password: str


@router.post("/access-refs/{ref_id}/reveal", response_model=RevealOut)
async def reveal_password(
    ref_id: uuid.UUID, principal: UserPrincipal, db: Db, request: Request, response: Response
) -> RevealOut:
    """Passwort für die Zwischenablage abrufen (nur mit dem Recht „Passwörter abrufen“)."""
    password = await docs.reveal_password(
        db, await docs.get_access(db, ref_id), principal.user, _store(request)
    )
    response.headers["Cache-Control"] = "no-store"
    return RevealOut(password=password)


class ExtraSecretIn(Input):
    label: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=50)]
    value: Password


@router.post(
    "/access-refs/{ref_id}/secrets", response_model=AccessOut, status_code=status.HTTP_201_CREATED
)
async def add_extra_secret(
    ref_id: uuid.UUID, body: ExtraSecretIn, principal: AdminPrincipal, db: Db, request: Request
) -> AccessOut:
    """Weiteres Geheimnis (PIN, Wiederherstellungsschlüssel …) verschlüsselt hinterlegen."""
    ref = await docs.get_access(db, ref_id)
    await docs.add_extra_secret(db, ref, body.label, body.value, principal.user, _store(request))
    return await _access_out(db, ref)


@router.delete("/access-refs/{ref_id}/secrets/{secret_id}", response_model=AccessOut)
async def delete_extra_secret(
    ref_id: uuid.UUID, secret_id: uuid.UUID, principal: AdminPrincipal, db: Db, request: Request
) -> AccessOut:
    ref = await docs.get_access(db, ref_id)
    await docs.delete_extra_secret(db, ref, secret_id, principal.user, _store(request))
    return await _access_out(db, ref)


class ExtraRevealOut(BaseModel):
    value: str


@router.post("/access-refs/{ref_id}/secrets/{secret_id}/reveal", response_model=ExtraRevealOut)
async def reveal_extra_secret(
    ref_id: uuid.UUID,
    secret_id: uuid.UUID,
    principal: UserPrincipal,
    db: Db,
    request: Request,
    response: Response,
) -> ExtraRevealOut:
    value = await docs.reveal_extra_secret(
        db, await docs.get_access(db, ref_id), secret_id, principal.user, _store(request)
    )
    response.headers["Cache-Control"] = "no-store"
    return ExtraRevealOut(value=value)


# ------------------------------------------------------------------ Hinweise


class WarningOut(BaseModel):
    code: str
    severity: str
    message: str
    asset_id: uuid.UUID | None
    asset_name: str | None
    record_id: uuid.UUID | None = None


@router.get("/warnings", response_model=list[WarningOut])
async def list_warnings(_: UserPrincipal, db: Db) -> list[WarningOut]:
    return [WarningOut(**w.__dict__) for w in await warnings.collect(db)]
