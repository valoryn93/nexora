"""Sammelt die Inhalte eines Berichts aus der Datenbank.

Normale Berichte enthalten nie Geheimnisse. Nur der Notfallexport übergibt einen
Secret-Speicher; dann stehen Passwörter und Geheimnisfelder im Klartext im Ergebnis,
das ausschließlich in ein verschlüsseltes Archiv geschrieben wird.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from nexora.db.models import (
    AccessRef,
    AccessSecret,
    Asset,
    AssetDoc,
    AssetFact,
    AssetStatus,
    Interface,
    IpAddress,
    Network,
    Service,
    Site,
)
from nexora.knowledge import fields as fdef
from nexora.services import assets as asset_service
from nexora.services import docs as doc_service
from nexora.services import knowledge, topology, warnings
from nexora.services.secrets import SecretStore

NETWORK_KIND_LABEL = {
    "management": "Management",
    "server": "Server",
    "clients": "Clients",
    "iot": "IoT",
    "dmz": "DMZ",
    "guest": "Gast",
    "vpn": "VPN",
    "wan": "WAN",
    "other": "Sonstiges",
}
ACCESS_CATEGORY_LABEL = {
    "admin": "Administrator",
    "service": "Dienstkonto",
    "device": "Gerät",
    "web": "Webportal",
    "provider": "Anbieter",
    "other": "Sonstiges",
}
HIDDEN_NOTE = "hinterlegt (verschlüsselt, nicht im Bericht)"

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
    "ups": "USV",
    "other": "Sonstiges",
}
TYPE_ORDER = list(TYPE_LABEL)
STATUS_LABEL = {"active": "aktiv", "missing": "nicht gefunden", "retired": "außer Betrieb"}
EDGE_LABEL = {
    "host": "Host/Gast",
    "connected": "Netzanbindung",
    "lldp": "LLDP",
    "fdb": "MAC-Tabelle",
    "manual": "manuell",
}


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
    role: str | None = None
    site: str | None = None


@dataclass
class RecordSection:
    template: str
    title: str
    site: str | None
    pinned: bool
    rows: list[tuple[str, str]]
    blocks: list[tuple[str, str]]  # Markdown-Felder: Bezeichnung, Text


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
    sites: list[tuple[str, str, str]] = field(default_factory=list)  # Name, Adresse, Umfang
    network_details: list[tuple[str, list[tuple[str, str]]]] = field(default_factory=list)
    records: list[RecordSection] = field(default_factory=list)
    # Notfallhandbuch: enthält Passwörter und Geheimnisse
    emergency: bool = False


Revealed = dict[uuid.UUID, list[tuple[str, str]]]


def _access_line(ref: AccessRef, revealed: Revealed | None = None) -> tuple[str, str]:
    category = ACCESS_CATEGORY_LABEL.get(ref.category, ref.category)
    secrets = (revealed or {}).get(ref.id)
    parts = [
        category if ref.category != "other" else None,
        f"Benutzer: {ref.username}" if ref.username else None,
        f"Adresse: {ref.url}" if ref.url else None,
        f"Ablage: {ref.storage_location}" if ref.storage_location else None,
    ]
    if secrets is not None:
        parts += [f"{label}: {value}" for label, value in secrets]
    elif ref.password_secret_id:
        parts.append("Passwort hinterlegt (verschlüsselt, nicht im Bericht)")
    parts.append(ref.notes)
    return ref.name, " · ".join(p for p in parts if p) or "–"


async def reveal_access(db: AsyncSession, store: SecretStore) -> Revealed:
    """Nur Notfallexport: alle Passwörter und weiteren Geheimnisse der Zugänge."""
    result: Revealed = {}
    refs = (await db.execute(select(AccessRef))).scalars().all()
    for ref in refs:
        if ref.password_secret_id:
            password = await store.read(db, ref.password_secret_id, doc_service.PASSWORD_PURPOSE)
            result.setdefault(ref.id, []).append(("Passwort", password))
    extras = await db.execute(select(AccessSecret).order_by(AccessSecret.created_at))
    for extra in extras.scalars():
        value = await store.read(db, extra.secret_id, doc_service.EXTRA_PURPOSE)
        result.setdefault(extra.access_id, []).append((extra.label, value))
    return result


def format_value(field: fdef.Field, value: Any, links: dict[str, dict[str, str]]) -> str:
    if field.type == "bool":
        return "ja" if value else "nein"
    if field.type == "date":
        try:
            return f"{value[8:10]}.{value[5:7]}.{value[0:4]}"
        except (TypeError, IndexError):
            return str(value)
    if field.type == "number":
        return f"{value:g}".replace(".", ",") if isinstance(value, float) else str(value)
    if field.type in fdef.REF_TYPES:
        items = value if isinstance(value, list) else [value]
        return ", ".join(links.get(str(i), {}).get("name", "(gelöscht)") for i in items)
    return str(value)


async def collect_records(
    db: AsyncSession, store: SecretStore | None = None
) -> list[RecordSection]:
    templates = {t.id: t for t, _ in await knowledge.list_templates(db)}
    order = {tid: i for i, tid in enumerate(templates)}
    views = await knowledge.list_records(db, knowledge.RecordFilter())
    views.sort(key=lambda v: (order.get(v.template.id, 999), v.record.title.lower()))
    sections: list[RecordSection] = []
    for v in views:
        rows: list[tuple[str, str]] = []
        blocks: list[tuple[str, str]] = []
        for f in fdef.load(v.template.fields):
            if f.type == "secret":
                if f.key not in v.secret_keys:
                    continue
                if store is None:
                    rows.append((f.label, HIDDEN_NOTE))
                else:
                    secret = await knowledge.read_secret(db, v.record, f.key, store)
                    rows.append((f.label, secret or "–"))
                continue
            value = v.record.values.get(f.key)
            if value is None:
                continue
            if f.type == "markdown":
                blocks.append((f.label, str(value)))
            else:
                rows.append((f.label, format_value(f, value, v.links)))
        sections.append(
            RecordSection(
                template=v.template.name,
                title=v.record.title,
                site=v.site.name if v.site else None,
                pinned=v.record.pinned,
                rows=rows,
                blocks=blocks,
            )
        )
    return sections


async def _section(
    db: AsyncSession,
    asset: Asset,
    names: dict[uuid.UUID, str],
    children: list[str],
    connected: list[str] | None = None,
    revealed: Revealed | None = None,
    sites: dict[uuid.UUID, str] | None = None,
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
        access=[_access_line(r, revealed) for r in access],
        doc=doc.content if doc and doc.content.strip() else None,
        children=children,
        os=asset_service.os_label(asset.asset_type, {f.key: f.value for f in facts}),
        connected_to=names.get(asset.connected_to_id) if asset.connected_to_id else None,
        connected=connected or [],
        role=asset.role,
        site=(sites or {}).get(asset.site_id) if asset.site_id else None,
    )


async def collect(
    db: AsyncSession, asset_id: uuid.UUID | None = None, *, store: SecretStore | None = None
) -> ReportData:
    """Berichtsinhalt. Mit ``store`` (nur Notfallexport) einschließlich Geheimnissen."""
    revealed = await reveal_access(db, store) if store is not None else None
    site_rows = list((await db.execute(select(Site).order_by(Site.name))).scalars())
    site_names = {s.id: s.name for s in site_rows}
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
            sites=site_names,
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
            db,
            a,
            names,
            sorted(children.get(a.id, [])),
            sorted(connected.get(a.id, [])),
            revealed,
            site_names,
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
    network_rows = list((await db.execute(select(Network).order_by(Network.cidr))).scalars())
    networks = [
        (
            n.name,
            str(n.cidr),
            str(n.vlan_id) if n.vlan_id else "–",
            str(n.gateway) if n.gateway else "–",
        )
        for n in network_rows
    ]
    network_details = []
    for n in network_rows:
        dns = [str(d) for d in n.dns_servers or []]
        detail = [
            ("Standort", site_names.get(n.site_id, "") if n.site_id else ""),
            ("Art", NETWORK_KIND_LABEL.get(n.kind or "", "")),
            ("IPv4-Netz", str(n.cidr)),
            ("IPv6-Präfix", str(n.ipv6_prefix) if n.ipv6_prefix else ""),
            ("VLAN", str(n.vlan_id) if n.vlan_id else ""),
            ("Gateway", str(n.gateway) if n.gateway else ""),
            ("DNS-Server 1", dns[0] if dns else ""),
            ("DNS-Server 2", dns[1] if len(dns) > 1 else ""),
            ("Weitere DNS-Server", ", ".join(dns[2:])),
            ("DNS-Suffix", n.dns_suffix or ""),
            ("DHCP-Bereich", n.dhcp_range or ""),
            ("Zweck", n.purpose or ""),
            ("Beschreibung", n.description or ""),
        ]
        network_details.append((n.name, [(k, v) for k, v in detail if v]))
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
        _access_line(r, revealed)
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
        sites=[
            (
                site.name,
                site.address or "–",
                f"{sum(1 for a in all_assets if a.site_id == site.id)} Assets, "
                f"{sum(1 for n in network_rows if n.site_id == site.id)} Netze",
            )
            for site in site_rows
        ],
        network_details=network_details,
        records=await collect_records(db, store),
        emergency=store is not None,
    )
