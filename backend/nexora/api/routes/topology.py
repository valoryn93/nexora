"""Topologie und Netzwerkscan."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Request, Response, status
from pydantic import BaseModel, Field, StringConstraints

from nexora.api.deps import AdminPrincipal, Db, UserPrincipal
from nexora.api.schemas import Input
from nexora.core.config import Settings
from nexora.services import scan, topology

router = APIRouter(tags=["topology"])


class Node(BaseModel):
    id: str
    kind: str
    label: str
    asset_type: str
    status: str
    health: str = "ok"
    vlans: list[int]


class Edge(BaseModel):
    id: str
    source: str
    target: str
    kind: str
    label: str | None
    manual_id: str | None = None


class GraphOut(BaseModel):
    nodes: list[Node]
    edges: list[Edge]


class EdgeIn(Input):
    source_asset_id: uuid.UUID
    target_asset_id: uuid.UUID
    label: Annotated[str, StringConstraints(strip_whitespace=True, max_length=100)] | None = None


class EdgeOut(BaseModel):
    id: uuid.UUID
    source_asset_id: uuid.UUID
    source_name: str
    target_asset_id: uuid.UUID
    target_name: str
    label: str | None
    created_at: datetime


class ScanIn(Input):
    cidr: Annotated[str, StringConstraints(strip_whitespace=True, min_length=7, max_length=50)]
    ports: list[int] | None = Field(default=None, max_length=100)


class JobRef(BaseModel):
    job_id: uuid.UUID


@router.get("/topology", response_model=GraphOut)
async def get_graph(_: UserPrincipal, db: Db, include_retired: bool = False) -> GraphOut:
    data: dict[str, Any] = await topology.graph(db, include_retired=include_retired)
    return GraphOut.model_validate(data)


@router.get("/topology/edges", response_model=list[EdgeOut])
async def list_edges(_: UserPrincipal, db: Db) -> list[EdgeOut]:
    return [
        EdgeOut(
            id=e.id,
            source_asset_id=e.source_asset_id,
            source_name=s,
            target_asset_id=e.target_asset_id,
            target_name=t,
            label=e.label,
            created_at=e.created_at,
        )
        for e, s, t in await topology.list_edges(db)
    ]


@router.post("/topology/edges", response_model=EdgeOut, status_code=status.HTTP_201_CREATED)
async def create_edge(body: EdgeIn, principal: AdminPrincipal, db: Db) -> EdgeOut:
    edge = await topology.create_edge(
        db, body.source_asset_id, body.target_asset_id, body.label or None, principal.user
    )
    names = {e.id: (s, t) for e, s, t in await topology.list_edges(db)}
    source_name, target_name = names[edge.id]
    return EdgeOut(
        id=edge.id,
        source_asset_id=edge.source_asset_id,
        source_name=source_name,
        target_asset_id=edge.target_asset_id,
        target_name=target_name,
        label=edge.label,
        created_at=edge.created_at,
    )


@router.delete("/topology/edges/{edge_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_edge(edge_id: uuid.UUID, principal: AdminPrincipal, db: Db) -> Response:
    await topology.delete_edge(db, edge_id, principal.user)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/scan", response_model=JobRef, status_code=status.HTTP_202_ACCEPTED)
async def start_scan(body: ScanIn, principal: AdminPrincipal, db: Db, request: Request) -> JobRef:
    settings: Settings = request.app.state.settings
    job = await scan.start(
        db,
        body.cidr,
        body.ports,
        principal.user,
        allow_loopback=settings.discovery.allow_loopback,
    )
    return JobRef(job_id=job.id)
