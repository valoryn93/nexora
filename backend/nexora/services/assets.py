"""Assets mit Schnittstellen, IP-Adressen, Fakten und Identitäten (manuelle Pflege)."""

from __future__ import annotations

import base64
import binascii
import ipaddress
import json
import re
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import Text, and_, cast, delete, func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from nexora.core.errors import ConflictError, NotFoundError, ValidationFailed, VersionConflict
from nexora.db.models import (
    Asset,
    AssetFact,
    AssetIdentity,
    AssetStatus,
    AssetType,
    IdentityKind,
    Interface,
    IpAddress,
    Network,
    RecordSource,
    User,
)
from nexora.services import history
from nexora.services.networks import reassign_addresses

# Felder, die von Hand gepflegt werden; werden sie gesetzt, sperrt Nexora sie für
# spätere Discovery-Läufe (locked_fields).
EDITABLE_FIELDS = (
    "name",
    "asset_type",
    "status",
    "parent_id",
    "connected_to_id",
    "hostname",
    "description",
    "role",
    "site_id",
    "location",
    "manufacturer",
    "model",
    "serial_number",
    "tags",
)
MAX_PARENT_DEPTH = 32
# Geräte, auf denen kein anderes System „laufen“ kann; sie taugen nur für „Verbunden mit“.
# Muss zur Migration 0012_connected_to passen.
NOT_A_HOST = frozenset(
    {
        AssetType.ROUTER,
        AssetType.FIREWALL,
        AssetType.SWITCH,
        AssetType.ACCESS_POINT,
        AssetType.PRINTER,
        AssetType.IOT,
        AssetType.CLIENT,
        AssetType.UPS,  # ab 1.2.0; gab es zur Zeit von Migration 0012 noch nicht
    }
)
# Gasttypen hängen in der Topologie immer als Baum unter ihrem Host bzw. ihrer Anbindung.
GUEST_TYPES = frozenset({AssetType.LXC, AssetType.VM})


def topology_parent(asset: Asset) -> uuid.UUID | None:
    """Übergeordneter Knoten in der Topologie: Anbindung vor Host."""
    return asset.connected_to_id or asset.parent_id


# --------------------------------------------------------------------- Abfragen


@dataclass(frozen=True)
class AssetFilter:
    q: str | None = None
    asset_type: AssetType | None = None
    status: AssetStatus | None = None
    parent_id: uuid.UUID | None = None
    tag: str | None = None
    site_id: uuid.UUID | None = None


def encode_cursor(name: str, asset_id: uuid.UUID) -> str:
    raw = json.dumps([name, str(asset_id)]).encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def decode_cursor(cursor: str) -> tuple[str, uuid.UUID]:
    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        name, asset_id = json.loads(base64.urlsafe_b64decode(padded))
        return str(name), uuid.UUID(asset_id)
    except (ValueError, TypeError, binascii.Error):
        raise ValidationFailed("Ungültiger Cursor.") from None


async def list_assets(
    db: AsyncSession, flt: AssetFilter, *, limit: int, cursor: str | None
) -> tuple[list[Asset], str | None]:
    stmt = select(Asset)
    if flt.q:
        pattern = "%" + flt.q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        # Suche auch über IP-Adressen und MACs der Schnittstellen
        address_match = (
            select(Interface.asset_id)
            .outerjoin(IpAddress, IpAddress.interface_id == Interface.id)
            .where(
                or_(
                    func.host(IpAddress.address).ilike(pattern),
                    cast(Interface.mac, Text).ilike(pattern),
                )
            )
        )
        stmt = stmt.where(
            or_(
                Asset.name.ilike(pattern),
                Asset.hostname.ilike(pattern),
                Asset.description.ilike(pattern),
                Asset.role.ilike(pattern),
                Asset.id.in_(address_match),
            )
        )
    if flt.asset_type:
        stmt = stmt.where(Asset.asset_type == flt.asset_type)
    if flt.status:
        stmt = stmt.where(Asset.status == flt.status)
    if flt.parent_id:
        stmt = stmt.where(Asset.parent_id == flt.parent_id)
    if flt.tag:
        stmt = stmt.where(Asset.tags.contains([flt.tag]))
    if flt.site_id:
        stmt = stmt.where(Asset.site_id == flt.site_id)
    if cursor:
        name, last_id = decode_cursor(cursor)
        stmt = stmt.where(or_(Asset.name > name, and_(Asset.name == name, Asset.id > last_id)))
    rows = list((await db.execute(stmt.order_by(Asset.name, Asset.id).limit(limit + 1))).scalars())
    next_cursor = None
    if len(rows) > limit:
        rows = rows[:limit]
        next_cursor = encode_cursor(rows[-1].name, rows[-1].id)
    return rows, next_cursor


async def get_asset(db: AsyncSession, asset_id: uuid.UUID, *, for_update: bool = False) -> Asset:
    asset = await db.get(Asset, asset_id, with_for_update=for_update)
    if asset is None:
        raise NotFoundError("Asset nicht gefunden.")
    return asset


async def asset_details(db: AsyncSession, asset: Asset) -> dict[str, Any]:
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
                .join(Interface, Interface.id == IpAddress.interface_id)
                .where(Interface.asset_id == asset.id)
                .order_by(IpAddress.address)
            )
        ).scalars()
    )
    facts = list(
        (
            await db.execute(
                select(AssetFact).where(AssetFact.asset_id == asset.id).order_by(AssetFact.key)
            )
        ).scalars()
    )
    children = list(
        (
            await db.execute(select(Asset).where(Asset.parent_id == asset.id).order_by(Asset.name))
        ).scalars()
    )
    parent = await db.get(Asset, asset.parent_id) if asset.parent_id else None
    connected_to = await db.get(Asset, asset.connected_to_id) if asset.connected_to_id else None
    connected = list(
        (
            await db.execute(
                select(Asset).where(Asset.connected_to_id == asset.id).order_by(Asset.name)
            )
        ).scalars()
    )
    parent_facts = (
        list((await db.execute(select(AssetFact).where(AssetFact.asset_id == parent.id))).scalars())
        if parent is not None and parent.asset_type == AssetType.PVE_NODE
        else None
    )
    return {
        "interfaces": interfaces,
        "addresses": addresses,
        "facts": facts,
        "children": children,
        "parent": parent,
        "connected_to": connected_to,
        "connected": connected,
        "network": await network_summary(db, interfaces, addresses, facts, parent_facts),
    }


def _ip_list(value: Any) -> list[str]:
    items = value if isinstance(value, list) else [value] if isinstance(value, str) else []
    result = []
    for item in items:
        try:
            result.append(str(ipaddress.ip_address(str(item))))
        except ValueError:
            continue
    return list(dict.fromkeys(result))


async def network_summary(
    db: AsyncSession,
    interfaces: list[Interface],
    addresses: list[IpAddress],
    facts: list[AssetFact],
    parent_facts: list[AssetFact] | None = None,
) -> dict[str, Any]:
    """Primäre Adresse (ohne Präfix) mit Subnetzmaske, Gateway und DNS.

    Vorrang: vom System erfasst (SSH) → aus der Proxmox-Konfiguration → vom Proxmox-Host
    (nur wenn das Gateway im Subnetz des Gastes liegt; DNS übernimmt ein LXC ohne eigenen
    Eintrag ohnehin vom Host) → aus dem Netz.
    """
    primary = next((a for a in addresses if a.is_primary), None)
    values = {f.key: f.value for f in facts}
    network = await db.get(Network, primary.network_id) if primary and primary.network_id else None
    result: dict[str, Any] = {
        "primary_address": None,
        "interface": None,
        "network": None,
        "subnet": None,
        "subnet_mask": None,
        "prefix_length": None,
        "gateway": None,
        "gateway_source": None,
        "dns_servers": [],
        "dns_source": None,
    }
    if primary is not None:
        iface = ipaddress.ip_interface(str(primary.address))
        result["primary_address"] = str(iface.ip)
        result["interface"] = next(
            (i.name for i in interfaces if i.id == primary.interface_id), None
        )
        subnet = ipaddress.ip_network(str(network.cidr)) if network is not None else iface.network
        result["subnet"] = str(subnet)
        result["prefix_length"] = subnet.prefixlen
        result["subnet_mask"] = (
            str(subnet.netmask) if subnet.version == 4 else f"/{subnet.prefixlen}"
        )
        if network is not None:
            result["network"] = {"id": network.id, "name": network.name, "cidr": str(network.cidr)}
    host = {f.key: f.value for f in parent_facts or []}
    subnet_of_guest = (
        ipaddress.ip_network(result["subnet"]) if result["subnet"] is not None else None
    )

    def host_gateway() -> list[str]:
        found = _ip_list(host.get("pve.gateway"))
        if (
            found
            and subnet_of_guest is not None
            and ipaddress.ip_address(found[0]) in subnet_of_guest
        ):
            return found
        return []

    for gw, source in (
        (_ip_list(values.get("network.gateway")), "system"),
        (_ip_list(values.get("pve.gateway")), "pve"),
        (host_gateway(), "host"),
        ([str(network.gateway)] if network is not None and network.gateway else [], "network"),
    ):
        if gw:
            result["gateway"], result["gateway_source"] = gw[0], source
            break
    for dns, source in (
        (_ip_list(values.get("network.dns")), "system"),
        (_ip_list(values.get("pve.nameserver")), "pve"),
        (_ip_list(host.get("pve.nameserver")) if parent_facts else [], "host"),
        (
            [str(d) for d in network.dns_servers]
            if network is not None and network.dns_servers
            else [],
            "network",
        ),
    ):
        if dns:
            result["dns_servers"], result["dns_source"] = dns, source
            break
    return result


_OS_TYPE_LABEL = {
    "l26": "Linux",
    "l24": "Linux",
    "debian": "Debian",
    "ubuntu": "Ubuntu",
    "alpine": "Alpine Linux",
    "centos": "CentOS",
    "fedora": "Fedora",
    "archlinux": "Arch Linux",
    "opensuse": "openSUSE",
    "nixos": "NixOS",
    "solaris": "Solaris",
    "other": "Sonstiges",
}
_OS_BY_ASSET_TYPE = {
    AssetType.PVE_NODE: "Proxmox VE",
    AssetType.PBS: "Proxmox Backup Server",
    AssetType.HOME_ASSISTANT: "Home Assistant",
}
# Netzwerkgeräte ohne erfasstes Betriebssystem bekommen keine Angabe und tauchen in der
# Betriebssystem-Statistik nicht auf.
_NO_OS_TYPES = frozenset(
    {AssetType.SWITCH, AssetType.ACCESS_POINT, AssetType.ROUTER, AssetType.UPS}
)
# Übrige Geräte ohne erfasstes Betriebssystem: gruppiert nach Gerätetyp statt „Unbekannt“
_FIRMWARE_BY_ASSET_TYPE = {
    AssetType.PRINTER: "Drucker-Firmware",
    AssetType.IOT: "IoT-Firmware",
}
_OS_KEYS = ("system.os_name", "os.type", "opnsense.version")


def os_label(asset_type: AssetType, values: dict[str, Any]) -> str | None:
    """Betriebssystem in lesbarer, gruppierbarer Form (z. B. „Debian 13“).

    ``None`` bei Netzwerkgeräten ohne erfasstes Betriebssystem.
    """
    name = values.get("system.os_name")
    if isinstance(name, str) and name.strip():
        label = re.sub(r"\s*\(.*?\)", "", name).replace(" GNU/Linux", "").strip()
        return label[:60]
    if asset_type in _OS_BY_ASSET_TYPE:
        return _OS_BY_ASSET_TYPE[asset_type]
    if values.get("opnsense.version") is not None:
        return "OPNsense"
    os_type = values.get("os.type")
    if isinstance(os_type, str) and os_type.strip():
        key = os_type.strip().lower()
        if key.startswith("win") or key in {"wxp", "w2k", "w2k3", "w2k8", "wvista"}:
            return "Windows"
        return _OS_TYPE_LABEL.get(key, os_type.strip()[:60])
    if asset_type in _NO_OS_TYPES:
        return None
    return _FIRMWARE_BY_ASSET_TYPE.get(asset_type, "Unbekannt")


async def os_counts(db: AsyncSession) -> dict[str, int]:
    """Anzahl Assets je Betriebssystem (ohne außer Betrieb genommene)."""
    assets = {
        a.id: a.asset_type
        for a in (
            await db.execute(select(Asset).where(Asset.status != AssetStatus.RETIRED))
        ).scalars()
    }
    values: dict[uuid.UUID, dict[str, Any]] = {}
    rows = await db.execute(
        select(AssetFact.asset_id, AssetFact.key, AssetFact.value).where(
            AssetFact.key.in_(_OS_KEYS)
        )
    )
    for asset_id, key, value in rows.all():
        values.setdefault(asset_id, {})[key] = value
    counts: dict[str, int] = {}
    for asset_id, asset_type in assets.items():
        label = os_label(asset_type, values.get(asset_id, {}))
        if label is not None:
            counts[label] = counts.get(label, 0) + 1
    return dict(sorted(counts.items(), key=lambda kv: (-kv[1], kv[0])))


# Ohne Lebenszeichen (Discovery, SSH, SNMP) seit dieser Zeit gilt ein Asset als „veraltet“.
STALE_AFTER = timedelta(hours=24)


def health(asset: Asset, now: datetime) -> str:
    """Statusampel: ok, stale (lange nicht gesehen), missing, inactive oder unknown."""
    if asset.status == AssetStatus.MISSING:
        return "missing"
    if asset.status in (AssetStatus.INACTIVE, AssetStatus.RETIRED):
        return "inactive"
    if asset.last_seen_at is None:
        return "unknown"
    return "ok" if now - asset.last_seen_at <= STALE_AFTER else "stale"


async def health_counts(db: AsyncSession, now: datetime) -> dict[str, int]:
    """Anzahl Assets je Ampelstufe (ohne außer Betrieb genommene)."""
    counts: dict[str, int] = {}
    for asset in (
        await db.execute(select(Asset).where(Asset.status != AssetStatus.RETIRED))
    ).scalars():
        key = health(asset, now)
        counts[key] = counts.get(key, 0) + 1
    return counts


async def list_extras(db: AsyncSession, rows: list[Asset]) -> dict[uuid.UUID, dict[str, Any]]:
    """Zusatzangaben für Listen: primäre Adresse, Betriebssystem, Host (je drei Abfragen)."""
    ids = [a.id for a in rows]
    extras: dict[uuid.UUID, dict[str, Any]] = {
        a.id: {
            "primary_address": None,
            "os": None,
            "parent_name": None,
            "connected_to_name": None,
            "site_name": None,
        }
        for a in rows
    }
    if not ids:
        return extras
    addresses = await db.execute(
        select(Interface.asset_id, IpAddress.address, IpAddress.is_primary)
        .join(IpAddress, IpAddress.interface_id == Interface.id)
        .where(Interface.asset_id.in_(ids))
        .order_by(IpAddress.is_primary.desc(), IpAddress.address)
    )
    for asset_id, address, _primary in addresses.all():
        if extras[asset_id]["primary_address"] is None:
            extras[asset_id]["primary_address"] = str(ipaddress.ip_interface(str(address)).ip)
    values: dict[uuid.UUID, dict[str, Any]] = {}
    facts = await db.execute(
        select(AssetFact.asset_id, AssetFact.key, AssetFact.value).where(
            AssetFact.asset_id.in_(ids), AssetFact.key.in_(_OS_KEYS)
        )
    )
    for asset_id, key, value in facts.all():
        values.setdefault(asset_id, {})[key] = value
    parent_ids = {x for a in rows for x in (a.parent_id, a.connected_to_id) if x}
    parents = (
        dict(
            (await db.execute(select(Asset.id, Asset.name).where(Asset.id.in_(parent_ids))))
            .tuples()
            .all()
        )
        if parent_ids
        else {}
    )
    site_ids = {a.site_id for a in rows if a.site_id}
    sites: dict[uuid.UUID, str] = {}
    if site_ids:
        from nexora.db.models import Site

        sites = dict(
            (await db.execute(select(Site.id, Site.name).where(Site.id.in_(site_ids))))
            .tuples()
            .all()
        )
    for a in rows:
        extras[a.id]["site_name"] = sites.get(a.site_id) if a.site_id else None
        extras[a.id]["os"] = os_label(a.asset_type, values.get(a.id, {}))
        extras[a.id]["parent_name"] = parents.get(a.parent_id) if a.parent_id else None
        extras[a.id]["connected_to_name"] = (
            parents.get(a.connected_to_id) if a.connected_to_id else None
        )
    return extras


async def counts_by_type(db: AsyncSession) -> dict[str, int]:
    rows = await db.execute(
        select(Asset.asset_type, func.count())
        .where(Asset.status != AssetStatus.RETIRED)
        .group_by(Asset.asset_type)
    )
    return {t.value: int(c) for t, c in rows.all()}


# --------------------------------------------------------------------- Prüfungen


async def _check_relations(
    db: AsyncSession,
    asset_id: uuid.UUID | None,
    parent_id: uuid.UUID | None,
    connected_to_id: uuid.UUID | None,
) -> None:
    """„Läuft auf“ und „Verbunden mit“ prüfen: Ziel existiert, passt und bildet keinen Kreis.

    Geprüft werden beide Ketten: die Host-Kette (nur „Läuft auf“) und die Kette der
    Topologie (je Asset „Verbunden mit“, sonst „Läuft auf“).
    """
    for target_id, label in ((parent_id, "Läuft auf"), (connected_to_id, "Verbunden mit")):
        if target_id is None:
            continue
        if asset_id is not None and target_id == asset_id:
            raise ValidationFailed(f"„{label}“ kann nicht auf das Asset selbst zeigen.")
        target = await db.get(Asset, target_id)
        if target is None:
            raise ValidationFailed(f"Das Asset bei „{label}“ existiert nicht.")
        if label == "Läuft auf" and target.asset_type in NOT_A_HOST:
            raise ValidationFailed(
                f"Auf „{target.name}“ kann nichts laufen. "
                "Für die Netzanbindung gibt es das Feld „Verbunden mit“."
            )

    async def walk(start: uuid.UUID | None, step: Any) -> None:
        current = start
        for _ in range(MAX_PARENT_DEPTH):
            if current is None:
                return
            if asset_id is not None and current == asset_id:
                raise ValidationFailed(
                    "Die Zuordnung ergibt einen Kreis – ein Asset kann nicht unter sich "
                    "selbst stehen."
                )
            node = await db.get(Asset, current)
            if node is None:
                return
            current = step(node)
        raise ValidationFailed("Die Hierarchie ist zu tief verschachtelt.")

    await walk(parent_id, lambda a: a.parent_id)
    await walk(connected_to_id or parent_id, topology_parent)


async def _sync_identity(
    db: AsyncSession,
    asset: Asset,
    kind: IdentityKind,
    value: str | None,
    *,
    previous: str | None = None,
) -> None:
    """Hält die Identität eines Feldes (Seriennummer, Hostname) aktuell."""
    if previous and previous != value:
        await db.execute(
            delete(AssetIdentity).where(
                AssetIdentity.asset_id == asset.id,
                AssetIdentity.kind == kind,
                AssetIdentity.value == previous.lower(),
            )
        )
    if not value:
        return
    normalized = value.lower()
    existing = (
        await db.execute(
            select(AssetIdentity).where(
                AssetIdentity.kind == kind, AssetIdentity.value == normalized
            )
        )
    ).scalar_one_or_none()
    if existing is not None:
        if existing.asset_id != asset.id:
            other = await db.get(Asset, existing.asset_id)
            label = {"serial": "Seriennummer", "hostname": "Hostname", "mac": "MAC-Adresse"}.get(
                kind.value, kind.value
            )
            raise ConflictError(
                f"{label} {value} gehört bereits zum Asset „{other.name if other else '?'}“."
            )
        return
    db.add(
        AssetIdentity(asset_id=asset.id, kind=kind, value=normalized, source=RecordSource.MANUAL)
    )


# --------------------------------------------------------------------- Assets


async def _check_site(db: AsyncSession, site_id: uuid.UUID | None) -> None:
    from nexora.services.knowledge import ensure_site

    await ensure_site(db, site_id)


async def create_asset(db: AsyncSession, data: dict[str, Any], actor: User) -> Asset:
    await _check_relations(db, None, data.get("parent_id"), data.get("connected_to_id"))
    await _check_site(db, data.get("site_id"))
    asset = Asset(**data, source=RecordSource.MANUAL)
    asset.locked_fields = sorted(k for k, v in data.items() if v not in (None, [], ""))
    db.add(asset)
    await db.flush()
    await _sync_identity(db, asset, IdentityKind.SERIAL, asset.serial_number)
    await _sync_identity(db, asset, IdentityKind.HOSTNAME, asset.hostname)
    await history.record(
        db,
        object_type="asset",
        object_id=asset.id,
        asset_id=asset.id,
        action="created",
        changes={k: history.jsonable(v) for k, v in data.items() if v not in (None, [])},
        actor=actor,
    )
    await db.flush()
    await db.refresh(asset)
    return asset


async def update_asset(
    db: AsyncSession, asset: Asset, data: dict[str, Any], *, expected_version: int, actor: User
) -> Asset:
    if asset.version != expected_version:
        raise VersionConflict()
    if data.get("site_id") is not None:
        await _check_site(db, data["site_id"])
    if "parent_id" in data or "connected_to_id" in data:
        await _check_relations(
            db,
            asset.id,
            data.get("parent_id", asset.parent_id),
            data.get("connected_to_id", asset.connected_to_id),
        )
    previous_serial, previous_hostname = asset.serial_number, asset.hostname
    diff = history.apply_changes(asset, data)
    if not diff:
        return asset
    asset.locked_fields = sorted(set(asset.locked_fields) | set(diff))
    asset.version += 1
    if "serial_number" in diff:
        await _sync_identity(
            db, asset, IdentityKind.SERIAL, asset.serial_number, previous=previous_serial
        )
    if "hostname" in diff:
        await _sync_identity(
            db, asset, IdentityKind.HOSTNAME, asset.hostname, previous=previous_hostname
        )
    await history.record(
        db,
        object_type="asset",
        object_id=asset.id,
        asset_id=asset.id,
        action="updated",
        changes=diff,
        actor=actor,
    )
    await db.flush()
    await db.refresh(asset)
    return asset


async def bulk_update(
    db: AsyncSession, ids: list[uuid.UUID], changes: dict[str, Any], actor: User
) -> tuple[int, int]:
    """Dieselben Änderungen für mehrere Assets, ganz oder gar nicht.

    Jedes Asset durchläuft die Prüfungen von ``update_asset``; scheitert eines, wird nichts
    geändert (die Transaktion wird zurückgerollt) und die Meldung nennt das Asset. Das
    Asset, auf das gezeigt wird, übergeht die Änderung für sich selbst. Die Änderungen
    stehen einzeln in der Historie jedes Assets.
    """
    # In fester Reihenfolge sperren, damit gleichzeitige Sammeländerungen nicht blockieren.
    rows = (
        (
            await db.execute(
                select(Asset).where(Asset.id.in_(ids)).order_by(Asset.id).with_for_update()
            )
        )
        .scalars()
        .all()
    )
    if len(rows) != len(ids):
        raise NotFoundError("Mindestens eines der ausgewählten Assets existiert nicht mehr.")
    updated = unchanged = 0
    for asset in sorted(rows, key=lambda a: a.name.lower()):
        data = {
            key: value
            for key, value in changes.items()
            if not (key in ("parent_id", "connected_to_id") and value == asset.id)
        }
        before = asset.version
        try:
            await update_asset(db, asset, data, expected_version=before, actor=actor)
        except ValidationFailed as exc:
            raise ValidationFailed(f"„{asset.name}“: {exc.detail}") from exc
        if asset.version != before:
            updated += 1
        else:
            unchanged += 1
    return updated, unchanged


async def delete_asset(db: AsyncSession, asset: Asset, actor: User) -> None:
    snapshot = {k: history.jsonable(getattr(asset, k)) for k in ("name", "asset_type", "hostname")}
    asset_id = asset.id
    await db.delete(asset)
    await db.flush()
    await history.record(
        db,
        object_type="asset",
        object_id=asset_id,
        asset_id=asset_id,
        action="deleted",
        changes=snapshot,
        actor=actor,
    )


async def asset_history(
    db: AsyncSession, asset_id: uuid.UUID, *, limit: int, before_id: int | None
) -> list[Any]:
    from nexora.db.models import ChangeEvent

    stmt = (
        select(ChangeEvent)
        .where(ChangeEvent.asset_id == asset_id)
        .order_by(ChangeEvent.id.desc())
        .limit(limit)
    )
    if before_id is not None:
        stmt = stmt.where(ChangeEvent.id < before_id)
    return list((await db.execute(stmt)).scalars())


# --------------------------------------------------------------------- Fakten


async def set_fact(db: AsyncSession, asset: Asset, key: str, value: Any, actor: User) -> AssetFact:
    fact = (
        await db.execute(
            select(AssetFact).where(AssetFact.asset_id == asset.id, AssetFact.key == key)
        )
    ).scalar_one_or_none()
    old = fact.value if fact else None
    if fact is None:
        fact = AssetFact(asset_id=asset.id, key=key, value=value, source=RecordSource.MANUAL)
        db.add(fact)
    else:
        fact.value = value
        fact.source = RecordSource.MANUAL
        fact.collected_at = func.now()
    await db.flush()
    if old != value:
        await history.record(
            db,
            object_type="fact",
            object_id=f"{asset.id}:{key}",
            asset_id=asset.id,
            action="updated" if old is not None else "created",
            changes={key: {"old": old, "new": value}},
            actor=actor,
        )
    await db.refresh(fact)
    return fact


async def delete_fact(db: AsyncSession, asset: Asset, key: str, actor: User) -> None:
    fact = (
        await db.execute(
            select(AssetFact).where(AssetFact.asset_id == asset.id, AssetFact.key == key)
        )
    ).scalar_one_or_none()
    if fact is None:
        raise NotFoundError("Eigenschaft nicht gefunden.")
    await history.record(
        db,
        object_type="fact",
        object_id=f"{asset.id}:{key}",
        asset_id=asset.id,
        action="deleted",
        changes={key: {"old": fact.value, "new": None}},
        actor=actor,
    )
    await db.delete(fact)


# --------------------------------------------------------------- Schnittstellen


async def get_interface(db: AsyncSession, interface_id: uuid.UUID) -> Interface:
    interface = await db.get(Interface, interface_id)
    if interface is None:
        raise NotFoundError("Schnittstelle nicht gefunden.")
    return interface


async def _sync_mac(db: AsyncSession, asset: Asset, new: str | None, old: str | None) -> None:
    await _sync_identity(db, asset, IdentityKind.MAC, new, previous=old)


async def create_interface(
    db: AsyncSession, asset: Asset, data: dict[str, Any], actor: User
) -> Interface:
    interface = Interface(asset_id=asset.id, **data)
    db.add(interface)
    try:
        await db.flush()
    except IntegrityError:
        await db.rollback()
        raise ConflictError(
            f"Die Schnittstelle {data['name']} gibt es an diesem Asset schon."
        ) from None
    await _sync_mac(db, asset, interface.mac, None)
    await history.record(
        db,
        object_type="interface",
        object_id=interface.id,
        asset_id=asset.id,
        action="created",
        changes={k: history.jsonable(v) for k, v in data.items() if v not in (None, [])},
        actor=actor,
    )
    await db.flush()
    await db.refresh(interface)
    return interface


async def update_interface(
    db: AsyncSession, interface: Interface, data: dict[str, Any], actor: User
) -> Interface:
    asset = await get_asset(db, interface.asset_id)
    old_mac = str(interface.mac) if interface.mac else None
    diff = history.apply_changes(interface, data)
    if not diff:
        return interface
    try:
        await db.flush()
    except IntegrityError:
        await db.rollback()
        raise ConflictError("Eine Schnittstelle mit diesem Namen gibt es schon.") from None
    if "mac" in diff:
        await _sync_mac(db, asset, data.get("mac"), old_mac)
    await history.record(
        db,
        object_type="interface",
        object_id=interface.id,
        asset_id=asset.id,
        action="updated",
        changes=diff,
        actor=actor,
    )
    await db.flush()
    await db.refresh(interface)
    return interface


async def delete_interface(db: AsyncSession, interface: Interface, actor: User) -> None:
    asset = await get_asset(db, interface.asset_id)
    if interface.mac:
        await _sync_mac(db, asset, None, str(interface.mac))
    await history.record(
        db,
        object_type="interface",
        object_id=interface.id,
        asset_id=asset.id,
        action="deleted",
        changes={"name": interface.name, "mac": history.jsonable(interface.mac)},
        actor=actor,
    )
    await db.delete(interface)


# -------------------------------------------------------------------- Adressen


def parse_interface_address(value: str) -> str:
    """Adresse mit optionaler Präfixlänge (192.168.10.5 oder 192.168.10.5/24)."""
    try:
        iface = ipaddress.ip_interface(value)
    except ValueError:
        raise ValidationFailed(f"'{value}' ist keine gültige IP-Adresse.") from None
    if iface.ip.is_unspecified or iface.ip.is_multicast:
        raise ValidationFailed(f"'{value}' ist als Host-Adresse nicht zulässig.")
    return str(iface)


async def conflicting_addresses(
    db: AsyncSession, address: str, exclude: uuid.UUID | None
) -> list[str]:
    """Andere Assets mit derselben IP-Adresse (Hinweis auf Konflikt, kein Fehler)."""
    host = str(ipaddress.ip_interface(address).ip)
    stmt = (
        select(Asset.name)
        .join(Interface, Interface.asset_id == Asset.id)
        .join(IpAddress, IpAddress.interface_id == Interface.id)
        .where(func.host(IpAddress.address) == host)
    )
    if exclude is not None:
        stmt = stmt.where(IpAddress.id != exclude)
    return sorted(set((await db.execute(stmt)).scalars()))


async def get_address(db: AsyncSession, address_id: uuid.UUID) -> IpAddress:
    address = await db.get(IpAddress, address_id)
    if address is None:
        raise NotFoundError("IP-Adresse nicht gefunden.")
    return address


async def add_address(
    db: AsyncSession, interface: Interface, raw: str, is_primary: bool, actor: User
) -> IpAddress:
    address_text = parse_interface_address(raw)
    if is_primary:
        await _clear_primary(db, interface.asset_id)
    address = IpAddress(interface_id=interface.id, address=address_text, is_primary=is_primary)
    db.add(address)
    try:
        await db.flush()
    except IntegrityError:
        await db.rollback()
        raise ConflictError(
            f"{address_text} ist dieser Schnittstelle bereits zugeordnet."
        ) from None
    await reassign_addresses(db)
    await history.record(
        db,
        object_type="ip_address",
        object_id=address.id,
        asset_id=interface.asset_id,
        action="created",
        changes={"address": address_text, "interface": interface.name, "is_primary": is_primary},
        actor=actor,
    )
    await db.flush()
    await db.refresh(address)
    return address


async def _clear_primary(db: AsyncSession, asset_id: uuid.UUID) -> None:
    await db.execute(
        update(IpAddress)
        .where(
            IpAddress.interface_id.in_(select(Interface.id).where(Interface.asset_id == asset_id))
        )
        .values(is_primary=False)
    )


async def set_primary(db: AsyncSession, address: IpAddress, actor: User) -> IpAddress:
    interface = await get_interface(db, address.interface_id)
    await _clear_primary(db, interface.asset_id)
    address.is_primary = True
    await history.record(
        db,
        object_type="ip_address",
        object_id=address.id,
        asset_id=interface.asset_id,
        action="updated",
        changes={"is_primary": {"old": False, "new": True}},
        actor=actor,
    )
    await db.flush()
    await db.refresh(address)
    return address


async def delete_address(db: AsyncSession, address: IpAddress, actor: User) -> None:
    interface = await get_interface(db, address.interface_id)
    await history.record(
        db,
        object_type="ip_address",
        object_id=address.id,
        asset_id=interface.asset_id,
        action="deleted",
        changes={"address": history.jsonable(address.address)},
        actor=actor,
    )
    await db.delete(address)
