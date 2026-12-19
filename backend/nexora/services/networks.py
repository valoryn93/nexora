"""Netze (VLANs, Subnetze) und die Zuordnung von IP-Adressen zu Netzen."""

from __future__ import annotations

import ipaddress
import re
import uuid
from typing import Any

from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from nexora.core.errors import ConflictError, NotFoundError, ValidationFailed, VersionConflict
from nexora.db.models import Network, RecordSource, User
from nexora.db.models.inventory import NETWORK_KINDS
from nexora.services import history

NetworkLike = ipaddress.IPv4Network | ipaddress.IPv6Network


def parse_cidr(value: str) -> NetworkLike:
    try:
        return ipaddress.ip_network(value, strict=True)
    except ValueError:
        try:
            suggestion = ipaddress.ip_network(value, strict=False)
        except ValueError:
            raise ValidationFailed(
                f"'{value}' ist kein gültiges Netz (z. B. 192.168.10.0/24)."
            ) from None
        raise ValidationFailed(
            f"'{value}' enthält gesetzte Host-Bits; gemeint ist vermutlich {suggestion}."
        ) from None


def validate_gateway(gateway: str | None, cidr: NetworkLike) -> str | None:
    if gateway is None:
        return None
    try:
        address = ipaddress.ip_address(gateway)
    except ValueError:
        raise ValidationFailed(f"'{gateway}' ist keine gültige IP-Adresse.") from None
    if address not in cidr:
        raise ValidationFailed(f"Das Gateway {address} liegt nicht im Netz {cidr}.")
    return str(address)


_DOMAIN = re.compile(
    r"^(?=.{1,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)*$",
    re.IGNORECASE,
)


def validate_extras(data: dict[str, Any], cidr: NetworkLike) -> None:
    """Prüft DNS-Suffix, DHCP-Bereich, IPv6-Präfix und Netzart (ändert ``data``)."""
    if data.get("dns_suffix") is not None:
        suffix = data["dns_suffix"].strip().rstrip(".")
        if not _DOMAIN.match(suffix):
            raise ValidationFailed(f"'{suffix}' ist kein gültiger DNS-Suffix.")
        data["dns_suffix"] = suffix
    if data.get("dhcp_range") is not None:
        data["dhcp_range"] = normalize_range(data["dhcp_range"], cidr)
    if data.get("ipv6_prefix") is not None:
        try:
            prefix = ipaddress.ip_network(data["ipv6_prefix"], strict=True)
        except ValueError:
            raise ValidationFailed(
                f"'{data['ipv6_prefix']}' ist kein gültiges IPv6-Präfix (z. B. fd00:10::/64)."
            ) from None
        if prefix.version != 6:
            raise ValidationFailed("Das IPv6-Präfix muss eine IPv6-Adresse sein.")
        data["ipv6_prefix"] = str(prefix)
    if data.get("kind") is not None and data["kind"] not in NETWORK_KINDS:
        raise ValidationFailed("Unbekannte Netzart.")


def normalize_range(value: str, cidr: NetworkLike) -> str:
    """„192.168.20.10-199“ oder „192.168.20.10-192.168.20.199“ → volle Schreibweise."""
    text = value.replace(" ", "").replace("–", "-")
    if "-" not in text:
        raise ValidationFailed("Den DHCP-Bereich bitte als „erste-letzte“ Adresse angeben.")
    first_raw, last_raw = text.split("-", 1)
    try:
        first = ipaddress.ip_address(first_raw)
        if last_raw.isdigit() and first.version == 4:
            last = ipaddress.ip_address(".".join([*first_raw.split(".")[:3], last_raw]))
        else:
            last = ipaddress.ip_address(last_raw)
    except ValueError:
        raise ValidationFailed(f"'{value}' ist kein gültiger Adressbereich.") from None
    if first not in cidr or last not in cidr:
        raise ValidationFailed(f"Der DHCP-Bereich liegt nicht im Netz {cidr}.")
    if int(last) < int(first):
        raise ValidationFailed("Im DHCP-Bereich steht die letzte Adresse vor der ersten.")
    return f"{first}-{last}"


async def reassign_addresses(db: AsyncSession) -> None:
    """Ordnet jede IP-Adresse dem spezifischsten passenden Netz zu."""
    await db.flush()
    await db.execute(
        text(
            """
            UPDATE ip_address AS a
            SET network_id = (
                SELECT n.id FROM network AS n
                -- Nur die Host-Adresse vergleichen (die Präfixlänge der Adresse zählt nicht)
                WHERE n.cidr >>= host(a.address)::inet
                ORDER BY masklen(n.cidr) DESC
                LIMIT 1
            )
            """
        )
    )


async def get_network(
    db: AsyncSession, network_id: uuid.UUID, *, for_update: bool = False
) -> Network:
    network = await db.get(Network, network_id, with_for_update=for_update)
    if network is None:
        raise NotFoundError("Netz nicht gefunden.")
    return network


async def list_networks(db: AsyncSession) -> list[tuple[Network, int]]:
    from nexora.db.models import IpAddress

    count = (
        select(func.count(IpAddress.id))
        .where(IpAddress.network_id == Network.id)
        .correlate(Network)
        .scalar_subquery()
    )
    rows = await db.execute(
        select(Network, count).order_by(Network.vlan_id.nulls_last(), Network.cidr)
    )
    return [(n, int(c)) for n, c in rows.all()]


async def create_network(db: AsyncSession, data: dict[str, Any], actor: User) -> Network:
    cidr = parse_cidr(data["cidr"])
    validate_extras(data, cidr)
    from nexora.services.knowledge import ensure_site

    await ensure_site(db, data.get("site_id"))
    network = Network(
        name=data["name"],
        vlan_id=data.get("vlan_id"),
        cidr=str(cidr),
        gateway=validate_gateway(data.get("gateway"), cidr),
        dns_servers=list(dict.fromkeys(data.get("dns_servers") or [])),
        purpose=data.get("purpose"),
        description=data.get("description"),
        site_id=data.get("site_id"),
        kind=data.get("kind"),
        dns_suffix=data.get("dns_suffix"),
        dhcp_range=data.get("dhcp_range"),
        ipv6_prefix=data.get("ipv6_prefix"),
    )
    db.add(network)
    try:
        await db.flush()
    except IntegrityError:
        await db.rollback()
        raise ConflictError(f"Das Netz {cidr} ist bereits erfasst.") from None
    await reassign_addresses(db)
    await history.record(
        db,
        object_type="network",
        object_id=network.id,
        action="created",
        changes={
            k: history.jsonable(getattr(network, k))
            for k in ("name", "vlan_id", "cidr", "gateway", "dns_servers", "purpose")
        },
        actor=actor,
    )
    return network


async def update_network(
    db: AsyncSession,
    network: Network,
    data: dict[str, Any],
    *,
    expected_version: int,
    actor: User,
) -> Network:
    if network.version != expected_version:
        raise VersionConflict()
    cidr = parse_cidr(data["cidr"]) if "cidr" in data else ipaddress.ip_network(str(network.cidr))
    if "cidr" in data:
        data["cidr"] = str(cidr)
    gateway = (
        data["gateway"]
        if "gateway" in data
        else (str(network.gateway) if network.gateway is not None else None)
    )
    validated_gateway = validate_gateway(gateway, cidr)
    if "cidr" in data and "dhcp_range" not in data and network.dhcp_range:
        data["dhcp_range"] = network.dhcp_range  # erneut gegen das neue Netz prüfen
    validate_extras(data, cidr)
    if data.get("site_id") is not None:
        from nexora.services.knowledge import ensure_site

        await ensure_site(db, data["site_id"])
    if "ipv6_prefix" in data and data["ipv6_prefix"] is not None:
        current_v6 = str(network.ipv6_prefix) if network.ipv6_prefix is not None else None
        if current_v6 == data["ipv6_prefix"]:
            data.pop("ipv6_prefix")
    if "gateway" in data or "cidr" in data:
        data["gateway"] = validated_gateway
    if "dns_servers" in data:
        data["dns_servers"] = list(dict.fromkeys(data["dns_servers"]))
        current = [str(d) for d in network.dns_servers or []]
        if current == data["dns_servers"]:
            data.pop("dns_servers")
    diff = history.apply_changes(network, data)
    if not diff:
        return network
    if network.source == RecordSource.DISCOVERY:
        # Von Hand geändert: die Discovery überschreibt diese Felder nicht mehr
        network.locked_fields = sorted(set(network.locked_fields) | set(diff))
    network.version += 1
    try:
        await db.flush()
    except IntegrityError:
        await db.rollback()
        raise ConflictError(f"Das Netz {cidr} ist bereits erfasst.") from None
    if "cidr" in diff:
        await reassign_addresses(db)
    await history.record(
        db,
        object_type="network",
        object_id=network.id,
        action="updated",
        changes=diff,
        actor=actor,
    )
    return network


async def bulk_update(
    db: AsyncSession, ids: list[uuid.UUID], changes: dict[str, Any], actor: User
) -> tuple[int, int]:
    """Dieselben Änderungen für mehrere Netze, ganz oder gar nicht (siehe Assets)."""
    rows = (
        (
            await db.execute(
                select(Network).where(Network.id.in_(ids)).order_by(Network.id).with_for_update()
            )
        )
        .scalars()
        .all()
    )
    if len(rows) != len(ids):
        raise NotFoundError("Mindestens eines der ausgewählten Netze existiert nicht mehr.")
    updated = unchanged = 0
    for network in sorted(rows, key=lambda n: n.name.lower()):
        before = network.version
        try:
            await update_network(db, network, dict(changes), expected_version=before, actor=actor)
        except ValidationFailed as exc:
            raise ValidationFailed(f"„{network.name}“: {exc.detail}") from exc
        if network.version != before:
            updated += 1
        else:
            unchanged += 1
    return updated, unchanged


async def delete_network(db: AsyncSession, network: Network, actor: User) -> None:
    snapshot = {k: history.jsonable(getattr(network, k)) for k in ("name", "vlan_id", "cidr")}
    network_id = network.id
    await db.delete(network)
    await reassign_addresses(db)
    await history.record(
        db,
        object_type="network",
        object_id=network_id,
        action="deleted",
        changes=snapshot,
        actor=actor,
    )
