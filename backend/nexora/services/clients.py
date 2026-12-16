"""Netzwerk-Clients aus DHCP und ARP: anzeigen, als Asset übernehmen, ignorieren."""

from __future__ import annotations

import ipaddress
import re
import uuid
from typing import Any, Literal

from sqlalchemy import Text, cast, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from nexora.core.errors import NexoraError, ValidationFailed
from nexora.db.models import AssetType, NetworkClient, User
from nexora.services import assets

Show = Literal["unknown", "known", "ignored", "all"]


async def list_clients(
    db: AsyncSession, *, show: Show, q: str | None, limit: int = 2000
) -> list[NetworkClient]:
    query = select(NetworkClient)
    if show == "unknown":
        query = query.where(NetworkClient.asset_id.is_(None), NetworkClient.ignored.is_(False))
    elif show == "known":
        query = query.where(NetworkClient.asset_id.is_not(None))
    elif show == "ignored":
        query = query.where(NetworkClient.ignored.is_(True))
    if q:
        term = f"%{q.replace('%', '').replace('_', '')}%"
        query = query.where(
            or_(
                NetworkClient.hostname.ilike(term),
                NetworkClient.vendor.ilike(term),
                cast(NetworkClient.mac, Text).ilike(term),
                cast(NetworkClient.address, Text).ilike(term),
                NetworkClient.interface.ilike(term),
            )
        )
    query = query.order_by(NetworkClient.address.nulls_last(), NetworkClient.mac).limit(limit)
    return list((await db.execute(query)).scalars())


def _asset_name(client: NetworkClient) -> str:
    if client.hostname:
        return client.hostname.split(".")[0][:100]
    suffix = (
        str(client.mac).replace(":", "")[-6:]
        if client.mac
        else str(client.address).split("/")[0].split(".")[-1]
    )
    vendor = re.sub(r"[^A-Za-z0-9 ._-]", "", client.vendor or "").strip()[:60]
    return f"{vendor or 'Gerät'} {suffix}"[:100]


async def accept(
    db: AsyncSession, ids: list[uuid.UUID], asset_type: AssetType, actor: User
) -> list[dict[str, Any]]:
    rows = {
        c.id: c
        for c in (
            await db.execute(
                select(NetworkClient).where(NetworkClient.id.in_(ids)).with_for_update()
            )
        ).scalars()
    }
    results: list[dict[str, Any]] = []
    for client_id in ids:
        client = rows.get(client_id)
        if client is None:
            results.append({"id": client_id, "ok": False, "error": "Den Client gibt es nicht."})
            continue
        if client.asset_id is not None:
            results.append(
                {"id": client_id, "ok": False, "error": "Bereits einem Asset zugeordnet."}
            )
            continue
        try:
            async with db.begin_nested():
                data: dict[str, Any] = {"name": _asset_name(client), "asset_type": asset_type}
                if client.hostname and "." in client.hostname:
                    data["hostname"] = client.hostname
                asset = await assets.create_asset(db, data, actor)
                interface = await assets.create_interface(
                    db,
                    asset,
                    {"name": "lan", "mac": str(client.mac) if client.mac else None},
                    actor,
                )
                if client.address is not None:
                    network = ipaddress.ip_address(str(client.address))
                    prefix = 32 if network.version == 4 else 128
                    await assets.add_address(db, interface, f"{network}/{prefix}", True, actor)
                client.asset_id = asset.id
            results.append({"id": client_id, "ok": True, "asset_id": asset.id, "name": asset.name})
        except NexoraError as exc:
            results.append({"id": client_id, "ok": False, "error": exc.detail})
    return results


async def set_ignored(db: AsyncSession, ids: list[uuid.UUID], ignored: bool) -> int:
    rows = list(
        (await db.execute(select(NetworkClient).where(NetworkClient.id.in_(ids)))).scalars()
    )
    if not rows:
        raise ValidationFailed("Keine passenden Clients gefunden.")
    for row in rows:
        row.ignored = ignored
    await db.flush()
    return len(rows)
