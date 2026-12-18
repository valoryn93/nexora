"""Topologie-Graph aus Bestand, Proxmox-Hierarchie, LLDP, MAC-Tabellen, Netzen und
manuellen Kanten. Der Graph wird bei jeder Anfrage aus den Daten berechnet; nur die
manuellen Kanten sind gespeichert und bleiben daher bei jeder Discovery erhalten."""

from __future__ import annotations

import ipaddress
import uuid
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from nexora.core import clock
from nexora.core.errors import ConflictError, NotFoundError, ValidationFailed
from nexora.db.models import (
    Asset,
    AssetStatus,
    Interface,
    InterfaceLink,
    IpAddress,
    Network,
    TopologyEdge,
    User,
)
from nexora.services import audit
from nexora.services.assets import GUEST_TYPES
from nexora.services.assets import health as asset_health


async def graph(db: AsyncSession, *, include_retired: bool = False) -> dict[str, Any]:
    query = select(Asset)
    if not include_retired:
        query = query.where(Asset.status != AssetStatus.RETIRED)
    assets = {a.id: a for a in (await db.execute(query)).scalars()}
    interfaces = {
        i.id: i
        for i in (
            await db.execute(select(Interface).where(Interface.asset_id.in_(list(assets))))
        ).scalars()
    }
    networks = {n.id: n for n in (await db.execute(select(Network))).scalars()}

    nodes: list[dict[str, Any]] = []
    now = clock.utcnow()
    vlans_by_asset: dict[uuid.UUID, set[int]] = {}
    for iface in interfaces.values():
        vlans_by_asset.setdefault(iface.asset_id, set()).update(iface.vlan_ids or [])
    for asset in assets.values():
        nodes.append(
            {
                "id": str(asset.id),
                "kind": "asset",
                "label": asset.name,
                "asset_type": asset.asset_type.value,
                "status": asset.status.value,
                "health": asset_health(asset, now),
                "vlans": sorted(vlans_by_asset.get(asset.id, set())),
            }
        )
    for network in networks.values():
        nodes.append(
            {
                "id": f"net:{network.id}",
                "kind": "network",
                "label": f"{network.name} ({network.cidr})",
                "asset_type": "network",
                "status": "active",
                "vlans": [network.vlan_id] if network.vlan_id else [],
            }
        )

    edges: dict[tuple[str, str, str], dict[str, Any]] = {}

    def add(source: str, target: str, kind: str, label: str | None, **extra: Any) -> None:
        a, b = (source, target) if kind in ("host", "connected") else sorted((source, target))
        key = (a, b, kind)
        if key in edges:
            if label and label not in (edges[key]["label"] or ""):
                edges[key]["label"] = ", ".join(filter(None, [edges[key]["label"], label]))
            return
        edges[key] = {
            "id": f"{kind}:{a}:{b}",
            "source": a,
            "target": b,
            "kind": kind,
            "label": label,
        } | extra

    # Gäste als Baum unter ihrer Anbindung („Verbunden mit“), sonst unter ihrem Host
    # („Läuft auf“), beschriftet mit Bridge und VLAN. Physische Geräte mit „Verbunden mit“
    # bekommen eine eigene Kante; die Karte ordnet sie wie bei LLDP unter ihr Gerät.
    for asset in assets.values():
        guest = asset.parent_id is not None or asset.asset_type in GUEST_TYPES
        upper = asset.connected_to_id if asset.connected_to_id in assets else None
        if upper is None and asset.parent_id in assets:
            upper = asset.parent_id
        if upper is None:
            continue
        if guest:
            labels = sorted(
                {
                    f"{i.bridge}{f' · VLAN {i.vlan_ids[0]}' if i.vlan_ids else ''}"
                    for i in interfaces.values()
                    if i.asset_id == asset.id and i.bridge
                }
            )
            add(str(upper), str(asset.id), "host", ", ".join(labels) or None)
        else:
            add(str(upper), str(asset.id), "connected", None)

    # LLDP und MAC-Tabellen
    links = (
        await db.execute(
            select(InterfaceLink).where(
                InterfaceLink.interface_id.in_(list(interfaces)),
                InterfaceLink.remote_asset_id.is_not(None),
            )
        )
    ).scalars()
    for link in links:
        local = interfaces.get(link.interface_id)
        if local is None or link.remote_asset_id not in assets:
            continue
        label = local.name + (f" ↔ {link.remote_port}" if link.remote_port else "")
        if link.vlan_id:
            label += f" · VLAN {link.vlan_id}"
        add(str(local.asset_id), str(link.remote_asset_id), link.kind, label)

    # Mitgliedschaft in Netzen (über IP-Adressen)
    rows = await db.execute(
        select(Interface.asset_id, IpAddress.network_id, IpAddress.address)
        .join(IpAddress, IpAddress.interface_id == Interface.id)
        .where(IpAddress.network_id.is_not(None), Interface.asset_id.in_(list(assets)))
    )
    for asset_id, network_id, address in rows.all():
        add(
            str(asset_id),
            f"net:{network_id}",
            "network",
            str(ipaddress.ip_interface(str(address)).ip),
        )

    # Manuelle Kanten
    for edge in (await db.execute(select(TopologyEdge))).scalars():
        if edge.source_asset_id in assets and edge.target_asset_id in assets:
            add(
                str(edge.source_asset_id),
                str(edge.target_asset_id),
                "manual",
                edge.label,
                manual_id=str(edge.id),
            )

    return {"nodes": nodes, "edges": list(edges.values())}


async def list_edges(db: AsyncSession) -> list[tuple[TopologyEdge, str, str]]:
    source = Asset.__table__.alias("source")
    target = Asset.__table__.alias("target")
    rows = await db.execute(
        select(TopologyEdge, source.c.name, target.c.name)
        .join(source, source.c.id == TopologyEdge.source_asset_id)
        .join(target, target.c.id == TopologyEdge.target_asset_id)
        .order_by(source.c.name, target.c.name)
    )
    return [(e, s, t) for e, s, t in rows.all()]


async def create_edge(
    db: AsyncSession, source_id: uuid.UUID, target_id: uuid.UUID, label: str | None, actor: User
) -> TopologyEdge:
    if source_id == target_id:
        raise ValidationFailed("Eine Verbindung braucht zwei verschiedene Assets.")
    for asset_id in (source_id, target_id):
        if await db.get(Asset, asset_id) is None:
            raise ValidationFailed("Mindestens ein Asset gibt es nicht.")
    exists = (
        await db.execute(
            select(TopologyEdge.id).where(
                or_(
                    (TopologyEdge.source_asset_id == source_id)
                    & (TopologyEdge.target_asset_id == target_id),
                    (TopologyEdge.source_asset_id == target_id)
                    & (TopologyEdge.target_asset_id == source_id),
                )
            )
        )
    ).first()
    if exists:
        raise ConflictError("Diese Verbindung gibt es schon.")
    edge = TopologyEdge(
        source_asset_id=source_id, target_asset_id=target_id, label=label, created_by=actor.id
    )
    db.add(edge)
    await db.flush()
    await audit.record(
        db,
        "topology.edge_created",
        actor=actor,
        object_type="topology_edge",
        object_id=edge.id,
        details={"label": label},
    )
    await db.refresh(edge)
    return edge


async def delete_edge(db: AsyncSession, edge_id: uuid.UUID, actor: User) -> None:
    edge = await db.get(TopologyEdge, edge_id)
    if edge is None:
        raise NotFoundError("Die Verbindung gibt es nicht.")
    await audit.record(
        db,
        "topology.edge_deleted",
        actor=actor,
        object_type="topology_edge",
        object_id=edge.id,
    )
    await db.delete(edge)
    await db.flush()
