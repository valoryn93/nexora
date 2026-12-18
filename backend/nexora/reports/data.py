"""Sammelt die Inhalte eines Berichts aus der Datenbank (ohne Geheimnisse)."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from nexora.db.models import (
    AccessRef,
    Asset,
    AssetDoc,
    AssetFact,
    AssetStatus,
    Interface,
    IpAddress,
    Network,
    Service,
)
from nexora.services import assets as asset_service
from nexora.services import topology, warnings

TYPE_LABEL = {
    "pve_node": "Proxmox-Host",
    "lxc": "LXC-Container",
    "vm": "Virtuelle Maschine",
    "pbs": "Proxmox Backup Server",
    "server": "Server",
    "nas": "NAS",
    "router": "Router",
    "firewall": "Firewall",
    "switch": "Switch",
    "access_point": "Access Point",
    "home_assistant": "Home Assistant",
    "client": "Client",
    "printer": "Drucker",
    "iot": "IoT-Gerät",
    "other": "Sonstiges",
}
TYPE_ORDER = list(TYPE_LABEL)
STATUS_LABEL = {"active": "aktiv", "missing": "nicht gefunden", "retired": "außer Betrieb"}
EDGE_LABEL = {"host": "Host/Gast", "lldp": "LLDP", "fdb": "MAC-Tabelle", "manual": "manuell"}


def _bytes(value: Any) -> str | None:
    if not isinstance(value, int | float) or value <= 0:
        return None
    size, unit = float(value), 0
    units = ["B", "KiB", "MiB", "GiB", "TiB"]
    while size >= 1024 and unit < len(units) - 1:
        size /= 1024
        unit += 1
    return f"{size:.1f} {units[unit]}".replace(".", ",")


def _summary_facts(values: dict[str, Any]) -> list[tuple[str, str]]:
    """Ausgewählte Eigenschaften in lesbarer Form."""
    rows: list[tuple[str, str]] = []

    def add(label: str, value: Any) -> None:
        if value not in (None, "", [], {}):
            rows.append((label, str(value)))

    add("Betriebssystem", values.get("system.os_name") or values.get("os.name"))
    add("Kernel", values.get("system.kernel"))
    cpu = values.get("system.cpu_count") or values.get("cpu.count")
    memory = _bytes(values.get("system.memory_bytes") or values.get("memory.total_bytes"))
    if cpu or memory:
        add("CPU / RAM", " · ".join(x for x in (f"{cpu} CPU" if cpu else None, memory) if x))
    add("Proxmox VE", values.get("pve.version"))
    add("PBS", values.get("pbs.version"))
    add("Home Assistant", values.get("ha.version"))
    if values.get("ha.integrations"):
        add("Integrationen", ", ".join(values["ha.integrations"][:40]))
    add("Geräte (HA)", values.get("ha.device_count"))
    add("Entitäten (HA)", values.get("ha.entity_count"))
    add("SNMP", values.get("snmp.sys_descr"))
    add("Sicherheitsupdates", values.get("system.security_updates") or None)
    add("Fehlgeschlagene Dienste", values.get("system.failed_services") or None)
    backup = values.get("backup")
    if isinstance(backup, dict):
        last = backup.get("last_at")
        add(
            "Sicherung",
            f"{backup.get('count', 0)} Stände, letzte {str(last)[:10] if last else '–'}, "
            f"Prüfung {backup.get('verify', '–')}",
        )
    return rows


@dataclass
class AssetSection:
    id: uuid.UUID
    name: str
    type_label: str
    status: str
    hostname: str | None
    parent: str | None
    location: str | None
    description: str | None
    manufacturer_model: str | None
    tags: list[str]
    network: dict[str, Any]
    facts: list[tuple[str, str]]
    interfaces: list[tuple[str, str, str]]  # Name, MAC/VLAN, Adressen
    services: list[tuple[str, str]]
    access: list[tuple[str, str]]
    doc: str | None
    children: list[str] = field(default_factory=list)
    os: str | None = "Unbekannt"
    connected_to: str | None = None
    connected: list[str] = field(default_factory=list)


@dataclass
class ReportData:
    title: str
    assets: list[AssetSection]
    networks: list[tuple[str, str, str, str]] = field(default_factory=list)
    warnings: list[tuple[str, str]] = field(default_factory=list)
    edges: list[tuple[str, str, str]] = field(default_factory=list)
    counts: list[tuple[str, int]] = field(default_factory=list)
    general_access: list[tuple[str, str]] = field(default_factory=list)
    os_counts: list[tuple[str, int]] = field(default_factory=list)


def _access_line(ref: AccessRef) -> tuple[str, str]:
    parts = [
        f"Benutzer: {ref.username}" if ref.username else None,
        f"Adresse: {ref.url}" if ref.url else None,
        f"Ablage: {ref.storage_location}" if ref.storage_location else None,
        "Passwort hinterlegt (verschlüsselt, nicht im Bericht)" if ref.password_secret_id else None,
        ref.notes,
    ]
    return ref.name, " · ".join(p for p in parts if p) or "–"


async def _section(
    db: AsyncSession,
    asset: Asset,
    names: dict[uuid.UUID, str],
    children: list[str],
    connected: list[str] | None = None,
) -> AssetSection:
    interfaces = list(
        (
            await db.execute(
                select(Interface).where(Interface.asset_id == asset.id).order_by(Interface.name)
            )
        ).scalars()
    )
    addresses = list(
        (
            await db.execute(
                select(IpAddress)
                .where(IpAddress.interface_id.in_([i.id for i in interfaces]))
                .order_by(IpAddress.address)
            )
        ).scalars()
    )
    facts = list(
        (await db.execute(select(AssetFact).where(AssetFact.asset_id == asset.id))).scalars()
    )
    network = await asset_service.network_summary(db, interfaces, addresses, facts)
    services = list(
        (
            await db.execute(
                select(Service).where(Service.asset_id == asset.id).order_by(Service.name)
            )
        ).scalars()
    )
    access = list(
        (
            await db.execute(
                select(AccessRef).where(AccessRef.asset_id == asset.id).order_by(AccessRef.name)
            )
        ).scalars()
    )
    doc = await db.get(AssetDoc, asset.id)
    iface_rows = []
    for iface in interfaces:
        detail = " ".join(
            x
            for x in (
                str(iface.mac) if iface.mac else None,
                f"VLAN {','.join(map(str, iface.vlan_ids))}" if iface.vlan_ids else None,
                f"an {iface.bridge}" if iface.bridge else None,
            )
            if x
        )
        ips = ", ".join(str(a.address) for a in addresses if a.interface_id == iface.id)
        iface_rows.append((iface.name, detail or "–", ips or "–"))
    return AssetSection(
        id=asset.id,
        name=asset.name,
        type_label=TYPE_LABEL.get(asset.asset_type.value, asset.asset_type.value),
        status=STATUS_LABEL.get(asset.status.value, asset.status.value),
        hostname=asset.hostname,
        parent=names.get(asset.parent_id) if asset.parent_id else None,
        location=asset.location,
        description=asset.description,
        manufacturer_model=" ".join(x for x in (asset.manufacturer, asset.model) if x) or None,
        tags=list(asset.tags or []),
        network=network,
        facts=_summary_facts({f.key: f.value for f in facts}),
        interfaces=iface_rows,
        services=[
            (
                s.name,
                " · ".join(
                    x
                    for x in (
                        f"{(s.protocol or '').upper()} {s.port or ''}".strip() or None,
                        s.url,
                        s.description,
                    )
                    if x
                )
                or "–",
            )
            for s in services
        ],
        access=[_access_line(r) for r in access],
        doc=doc.content if doc and doc.content.strip() else None,
        children=children,
        os=asset_service.os_label(asset.asset_type, {f.key: f.value for f in facts}),
        connected_to=names.get(asset.connected_to_id) if asset.connected_to_id else None,
        connected=connected or [],
    )


async def collect(db: AsyncSession, asset_id: uuid.UUID | None = None) -> ReportData:
    all_assets = list(
        (await db.execute(select(Asset).where(Asset.status != AssetStatus.RETIRED))).scalars()
    )
    names = {a.id: a.name for a in all_assets}
    children: dict[uuid.UUID, list[str]] = {}
    connected: dict[uuid.UUID, list[str]] = {}
    for a in all_assets:
        if a.parent_id:
            children.setdefault(a.parent_id, []).append(a.name)
        if a.connected_to_id:
            connected.setdefault(a.connected_to_id, []).append(a.name)

    if asset_id is not None:
        asset = await db.get(Asset, asset_id)
        if asset is None:
            raise LookupError("Das Asset gibt es nicht.")
        section = await _section(
            db,
            asset,
            names,
            sorted(children.get(asset.id, [])),
            sorted(connected.get(asset.id, [])),
        )
        own = [
            (w.severity, w.message) for w in await warnings.collect(db) if w.asset_id == asset.id
        ]
        return ReportData(title=f"Asset {asset.name}", assets=[section], warnings=own)

    ordered = sorted(
        all_assets,
        key=lambda a: (
            TYPE_ORDER.index(a.asset_type.value) if a.asset_type.value in TYPE_ORDER else 99,
            a.name.lower(),
        ),
    )
    sections = [
        await _section(
            db, a, names, sorted(children.get(a.id, [])), sorted(connected.get(a.id, []))
        )
        for a in ordered
    ]
    os_counts: dict[str, int] = {}
    for section in sections:
        if section.os is not None:
            os_counts[section.os] = os_counts.get(section.os, 0) + 1
    counts: dict[str, int] = {}
    for a in all_assets:
        label = TYPE_LABEL.get(a.asset_type.value, a.asset_type.value)
        counts[label] = counts.get(label, 0) + 1
    networks = [
        (
            n.name,
            str(n.cidr),
            str(n.vlan_id) if n.vlan_id else "–",
            str(n.gateway) if n.gateway else "–",
        )
        for n in (await db.execute(select(Network).order_by(Network.cidr))).scalars()
    ]
    graph = await topology.graph(db)
    labels = {n["id"]: n["label"] for n in graph["nodes"]}
    edges = [
        (
            f"{labels.get(e['source'], '?')} — {labels.get(e['target'], '?')}",
            EDGE_LABEL.get(e["kind"], e["kind"]),
            e["label"] or "",
        )
        for e in graph["edges"]
        if e["kind"] != "network"
    ]
    general = [
        _access_line(r)
        for r in (
            await db.execute(
                select(AccessRef).where(AccessRef.asset_id.is_(None)).order_by(AccessRef.name)
            )
        ).scalars()
    ]
    return ReportData(
        title="Homelab-Dokumentation",
        assets=sections,
        networks=networks,
        warnings=[
            (w.severity, f"{w.asset_name}: {w.message}" if w.asset_name else w.message)
            for w in await warnings.collect(db)
        ],
        edges=sorted(edges),
        counts=sorted(counts.items(), key=lambda x: -x[1]),
        general_access=general,
        os_counts=sorted(os_counts.items(), key=lambda x: (-x[1], x[0])),
    )
