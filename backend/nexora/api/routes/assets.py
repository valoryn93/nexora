"""Assets, Schnittstellen, IP-Adressen, Eigenschaften und Historie."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Header, Query, Response, status

from nexora.api.deps import AdminPrincipal, Db, UserPrincipal, parse_if_match
from nexora.api.schemas_inventory import (
    AddressIn,
    AddressOut,
    AssetBulkIn,
    AssetBulkOut,
    AssetCreateIn,
    AssetDetailOut,
    AssetListItem,
    AssetOut,
    AssetPage,
    AssetRef,
    AssetUpdateIn,
    ChangeEventOut,
    FactIn,
    FactKey,
    FactOut,
    InterfaceIn,
    InterfaceOut,
    InterfaceUpdateIn,
    NetworkSummaryOut,
)
from nexora.core import clock
from nexora.db.models import Asset, AssetStatus, AssetType
from nexora.services import assets

router = APIRouter(tags=["assets"])


def _ref(asset: Asset) -> AssetRef:
    return AssetRef(id=asset.id, name=asset.name, asset_type=asset.asset_type)


async def _detail(db: Db, asset: Asset) -> AssetDetailOut:
    details = await assets.asset_details(db, asset)
    addresses = [
        AddressOut.of(a, await assets.conflicting_addresses(db, str(a.address), a.id))
        for a in details["addresses"]
    ]
    return AssetDetailOut(
        asset=AssetOut.of(asset),
        parent=_ref(details["parent"]) if details["parent"] else None,
        children=[_ref(c) for c in details["children"]],
        connected_to=_ref(details["connected_to"]) if details["connected_to"] else None,
        connected=[_ref(c) for c in details["connected"]],
        interfaces=[InterfaceOut.of(i) for i in details["interfaces"]],
        addresses=addresses,
        facts=[FactOut.of(f) for f in details["facts"]],
        network=NetworkSummaryOut.model_validate(details["network"]),
    )


@router.get("/assets", response_model=AssetPage)
async def list_assets(
    _: UserPrincipal,
    db: Db,
    q: Annotated[str | None, Query(max_length=100)] = None,
    asset_type: AssetType | None = None,
    status_filter: Annotated[AssetStatus | None, Query(alias="status")] = None,
    parent_id: uuid.UUID | None = None,
    tag: Annotated[str | None, Query(max_length=50)] = None,
    site_id: uuid.UUID | None = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    cursor: Annotated[str | None, Query(max_length=500)] = None,
) -> AssetPage:
    flt = assets.AssetFilter(
        q=q.strip() if q and q.strip() else None,
        asset_type=asset_type,
        status=status_filter,
        parent_id=parent_id,
        tag=tag.lower() if tag else None,
        site_id=site_id,
    )
    rows, next_cursor = await assets.list_assets(db, flt, limit=limit, cursor=cursor)
    extras = await assets.list_extras(db, rows)
    now = clock.utcnow()
    items = [
        AssetListItem.model_validate(
            AssetOut.of(a).model_dump() | extras[a.id] | {"health": assets.health(a, now)}
        )
        for a in rows
    ]
    return AssetPage(items=items, next_cursor=next_cursor)


@router.post("/assets", response_model=AssetDetailOut, status_code=status.HTTP_201_CREATED)
async def create_asset(body: AssetCreateIn, principal: AdminPrincipal, db: Db) -> AssetDetailOut:
    asset = await assets.create_asset(db, body.model_dump(), principal.user)
    return await _detail(db, asset)


@router.post("/assets/bulk-update", response_model=AssetBulkOut)
async def bulk_update_assets(body: AssetBulkIn, principal: AdminPrincipal, db: Db) -> AssetBulkOut:
    updated, unchanged = await assets.bulk_update(
        db, body.ids, body.changes.model_dump(exclude_unset=True), principal.user
    )
    return AssetBulkOut(updated=updated, unchanged=unchanged)


@router.get("/assets/{asset_id}", response_model=AssetDetailOut)
async def get_asset(asset_id: uuid.UUID, _: UserPrincipal, db: Db) -> AssetDetailOut:
    return await _detail(db, await assets.get_asset(db, asset_id))


@router.patch("/assets/{asset_id}", response_model=AssetDetailOut)
async def update_asset(
    asset_id: uuid.UUID,
    body: AssetUpdateIn,
    principal: AdminPrincipal,
    db: Db,
    response: Response,
    if_match: Annotated[str | None, Header()] = None,
) -> AssetDetailOut:
    expected = parse_if_match(if_match)
    asset = await assets.get_asset(db, asset_id, for_update=True)
    updated = await assets.update_asset(
        db,
        asset,
        body.model_dump(exclude_unset=True),
        expected_version=expected,
        actor=principal.user,
    )
    response.headers["ETag"] = f'"{updated.version}"'
    return await _detail(db, updated)


@router.delete("/assets/{asset_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_asset(asset_id: uuid.UUID, principal: AdminPrincipal, db: Db) -> Response:
    await assets.delete_asset(db, await assets.get_asset(db, asset_id), principal.user)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/assets/{asset_id}/history", response_model=list[ChangeEventOut])
async def asset_history(
    asset_id: uuid.UUID,
    _: UserPrincipal,
    db: Db,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    before_id: Annotated[int | None, Query(ge=1)] = None,
) -> list[ChangeEventOut]:
    events = await assets.asset_history(db, asset_id, limit=limit, before_id=before_id)
    return [ChangeEventOut.of(e) for e in events]


# -------------------------------------------------------------------- Fakten


@router.put("/assets/{asset_id}/facts/{key}", response_model=FactOut)
async def set_fact(
    asset_id: uuid.UUID, key: FactKey, body: FactIn, principal: AdminPrincipal, db: Db
) -> FactOut:
    asset = await assets.get_asset(db, asset_id)
    return FactOut.of(await assets.set_fact(db, asset, key, body.value, principal.user))


@router.delete("/assets/{asset_id}/facts/{key}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_fact(
    asset_id: uuid.UUID, key: FactKey, principal: AdminPrincipal, db: Db
) -> Response:
    asset = await assets.get_asset(db, asset_id)
    await assets.delete_fact(db, asset, key, principal.user)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# ------------------------------------------------------------ Schnittstellen


@router.post(
    "/assets/{asset_id}/interfaces",
    response_model=InterfaceOut,
    status_code=status.HTTP_201_CREATED,
)
async def create_interface(
    asset_id: uuid.UUID, body: InterfaceIn, principal: AdminPrincipal, db: Db
) -> InterfaceOut:
    asset = await assets.get_asset(db, asset_id)
    return InterfaceOut.of(
        await assets.create_interface(db, asset, body.model_dump(), principal.user)
    )


@router.patch("/interfaces/{interface_id}", response_model=InterfaceOut)
async def update_interface(
    interface_id: uuid.UUID, body: InterfaceUpdateIn, principal: AdminPrincipal, db: Db
) -> InterfaceOut:
    interface = await assets.get_interface(db, interface_id)
    updated = await assets.update_interface(
        db, interface, body.model_dump(exclude_unset=True), principal.user
    )
    return InterfaceOut.of(updated)


@router.delete("/interfaces/{interface_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_interface(interface_id: uuid.UUID, principal: AdminPrincipal, db: Db) -> Response:
    await assets.delete_interface(db, await assets.get_interface(db, interface_id), principal.user)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# ------------------------------------------------------------------ Adressen


@router.post(
    "/interfaces/{interface_id}/addresses",
    response_model=AddressOut,
    status_code=status.HTTP_201_CREATED,
)
async def add_address(
    interface_id: uuid.UUID, body: AddressIn, principal: AdminPrincipal, db: Db
) -> AddressOut:
    interface = await assets.get_interface(db, interface_id)
    address = await assets.add_address(db, interface, body.address, body.is_primary, principal.user)
    conflicts = await assets.conflicting_addresses(db, str(address.address), address.id)
    return AddressOut.of(address, conflicts)


@router.post("/addresses/{address_id}/primary", response_model=AddressOut)
async def set_primary(address_id: uuid.UUID, principal: AdminPrincipal, db: Db) -> AddressOut:
    address = await assets.set_primary(db, await assets.get_address(db, address_id), principal.user)
    return AddressOut.of(address)


@router.delete("/addresses/{address_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_address(address_id: uuid.UUID, principal: AdminPrincipal, db: Db) -> Response:
    await assets.delete_address(db, await assets.get_address(db, address_id), principal.user)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
