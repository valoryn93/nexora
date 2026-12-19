"""Netze (VLANs, Subnetze)."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Header, Response, status
from sqlalchemy import select

from nexora.api.deps import AdminPrincipal, Db, UserPrincipal, parse_if_match
from nexora.api.schemas_inventory import (
    AssetRef,
    BulkOut,
    NetworkAddressOut,
    NetworkBulkIn,
    NetworkDetailOut,
    NetworkIn,
    NetworkOut,
    NetworkUpdateIn,
)
from nexora.db.models import Asset, Interface, IpAddress
from nexora.services import networks

router = APIRouter(prefix="/networks", tags=["networks"])


async def _out(db: Db, network_id: uuid.UUID) -> NetworkOut:
    for network, count in await networks.list_networks(db):
        if network.id == network_id:
            return NetworkOut.of(network, count)
    raise RuntimeError("Netz nach dem Speichern nicht gefunden")  # pragma: no cover


@router.get("", response_model=list[NetworkOut])
async def list_networks(_: UserPrincipal, db: Db) -> list[NetworkOut]:
    return [NetworkOut.of(n, c) for n, c in await networks.list_networks(db)]


@router.post("", response_model=NetworkOut, status_code=status.HTTP_201_CREATED)
async def create_network(body: NetworkIn, principal: AdminPrincipal, db: Db) -> NetworkOut:
    network = await networks.create_network(db, body.model_dump(), principal.user)
    return await _out(db, network.id)


@router.post("/bulk-update", response_model=BulkOut)
async def bulk_update_networks(body: NetworkBulkIn, principal: AdminPrincipal, db: Db) -> BulkOut:
    updated, unchanged = await networks.bulk_update(
        db, body.ids, body.changes.model_dump(exclude_unset=True), principal.user
    )
    return BulkOut(updated=updated, unchanged=unchanged)


@router.get("/{network_id}", response_model=NetworkDetailOut)
async def get_network(network_id: uuid.UUID, _: UserPrincipal, db: Db) -> NetworkDetailOut:
    network = await networks.get_network(db, network_id)
    rows = await db.execute(
        select(IpAddress, Interface.name, Asset)
        .join(Interface, Interface.id == IpAddress.interface_id)
        .join(Asset, Asset.id == Interface.asset_id)
        .where(IpAddress.network_id == network.id)
        .order_by(IpAddress.address)
    )
    addresses = [
        NetworkAddressOut(
            address=str(ip.address),
            asset=AssetRef(id=asset.id, name=asset.name, asset_type=asset.asset_type),
            interface=iface_name,
            is_primary=ip.is_primary,
        )
        for ip, iface_name, asset in rows.all()
    ]
    return NetworkDetailOut(network=await _out(db, network.id), addresses=addresses)


@router.patch("/{network_id}", response_model=NetworkOut)
async def update_network(
    network_id: uuid.UUID,
    body: NetworkUpdateIn,
    principal: AdminPrincipal,
    db: Db,
    response: Response,
    if_match: Annotated[str | None, Header()] = None,
) -> NetworkOut:
    expected = parse_if_match(if_match)
    network = await networks.get_network(db, network_id, for_update=True)
    updated = await networks.update_network(
        db,
        network,
        body.model_dump(exclude_unset=True),
        expected_version=expected,
        actor=principal.user,
    )
    response.headers["ETag"] = f'"{updated.version}"'
    return await _out(db, updated.id)


@router.delete("/{network_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_network(network_id: uuid.UUID, principal: AdminPrincipal, db: Db) -> Response:
    await networks.delete_network(db, await networks.get_network(db, network_id), principal.user)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
