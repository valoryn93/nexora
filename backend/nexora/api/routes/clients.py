"""Netzwerk-Clients aus DHCP-Leases und ARP (OPNsense)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Query
from pydantic import BaseModel, Field

from nexora.api.deps import AdminPrincipal, Db, UserPrincipal
from nexora.api.schemas import Input
from nexora.db.models import AssetType, NetworkClient
from nexora.services import clients

router = APIRouter(prefix="/network-clients", tags=["network-clients"])


class ClientOut(BaseModel):
    id: uuid.UUID
    mac: str | None
    address: str | None
    hostname: str | None
    vendor: str | None
    interface: str | None
    seen_via: str
    open_ports: list[int]
    asset_id: uuid.UUID | None
    ignored: bool
    first_seen_at: datetime
    last_seen_at: datetime

    @classmethod
    def of(cls, c: NetworkClient) -> ClientOut:
        return cls(
            id=c.id,
            mac=str(c.mac) if c.mac else None,
            address=str(c.address).split("/")[0] if c.address is not None else None,
            hostname=c.hostname,
            vendor=c.vendor,
            interface=c.interface,
            seen_via=c.seen_via,
            open_ports=list(c.open_ports or []),
            asset_id=c.asset_id,
            ignored=c.ignored,
            first_seen_at=c.first_seen_at,
            last_seen_at=c.last_seen_at,
        )


class AcceptIn(Input):
    ids: list[uuid.UUID] = Field(min_length=1, max_length=500)
    asset_type: AssetType = AssetType.CLIENT


class IgnoreIn(Input):
    ids: list[uuid.UUID] = Field(min_length=1, max_length=500)
    ignored: bool = True


class ResultOut(BaseModel):
    id: uuid.UUID
    ok: bool
    asset_id: uuid.UUID | None = None
    name: str | None = None
    error: str | None = None


@router.get("", response_model=list[ClientOut])
async def list_clients(
    _: UserPrincipal,
    db: Db,
    show: Literal["unknown", "known", "ignored", "all"] = "unknown",
    q: Annotated[str | None, Query(max_length=100)] = None,
) -> list[ClientOut]:
    rows = await clients.list_clients(db, show=show, q=q.strip() if q else None)
    return [ClientOut.of(c) for c in rows]


@router.post("/accept", response_model=list[ResultOut])
async def accept(body: AcceptIn, principal: AdminPrincipal, db: Db) -> list[ResultOut]:
    ids = list(dict.fromkeys(body.ids))
    results = await clients.accept(db, ids, body.asset_type, principal.user)
    return [ResultOut.model_validate(r) for r in results]


@router.post("/ignore")
async def ignore(body: IgnoreIn, _: AdminPrincipal, db: Db) -> dict[str, int]:
    return {"changed": await clients.set_ignored(db, list(dict.fromkeys(body.ids)), body.ignored)}
