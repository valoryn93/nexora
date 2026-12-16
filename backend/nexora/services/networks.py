"""Netze (VLANs, Subnetze) und die Zuordnung von IP-Adressen zu Netzen."""

from __future__ import annotations

import ipaddress
import uuid
from typing import Any

from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from nexora.core.errors import ConflictError, NotFoundError, ValidationFailed, VersionConflict
from nexora.db.models import Network, RecordSource, User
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
    network = Network(
        name=data["name"],
        vlan_id=data.get("vlan_id"),
        cidr=str(cidr),
        gateway=validate_gateway(data.get("gateway"), cidr),
        dns_servers=list(dict.fromkeys(data.get("dns_servers") or [])),
        purpose=data.get("purpose"),
        description=data.get("description"),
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
