"""Globale Suche (Kopfzeile der Oberfläche)."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Query
from pydantic import BaseModel

from nexora.api.deps import Db, UserPrincipal
from nexora.services import search as search_service

router = APIRouter(tags=["search"])


class AssetHit(BaseModel):
    id: uuid.UUID
    name: str
    asset_type: str
    primary_address: str | None


class NetworkHit(BaseModel):
    id: uuid.UUID
    name: str
    cidr: str


class ServiceHit(BaseModel):
    id: uuid.UUID
    name: str
    asset_id: uuid.UUID
    asset_name: str
    url: str | None


class AccessHit(BaseModel):
    id: uuid.UUID
    name: str
    asset_id: uuid.UUID | None
    asset_name: str | None
    username: str | None


class RecordHit(BaseModel):
    id: uuid.UUID
    title: str
    template: str
    template_id: uuid.UUID


class SiteHit(BaseModel):
    id: uuid.UUID
    name: str


class SearchOut(BaseModel):
    assets: list[AssetHit]
    networks: list[NetworkHit]
    services: list[ServiceHit]
    access: list[AccessHit]
    records: list[RecordHit] = []
    sites: list[SiteHit] = []


@router.get("/search", response_model=SearchOut)
async def search(
    _: UserPrincipal, db: Db, q: Annotated[str, Query(min_length=2, max_length=100)]
) -> SearchOut:
    term = q.strip()
    if len(term) < 2:
        return SearchOut(assets=[], networks=[], services=[], access=[])
    return SearchOut.model_validate(await search_service.search(db, term))
