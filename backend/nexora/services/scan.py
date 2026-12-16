"""Netzwerkscan starten und Ergebnisse in die Netzwerk-Clients übernehmen."""

from __future__ import annotations

import ipaddress
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from nexora.core import clock
from nexora.core.errors import ConflictError, ValidationFailed
from nexora.db.models import (
    AssetIdentity,
    IdentityKind,
    Interface,
    IpAddress,
    Job,
    NetworkClient,
    User,
)
from nexora.jobs import queue
from nexora.scan.scanner import HostResult, ScanError, validate_network, validate_ports
from nexora.services import audit


async def start(
    db: AsyncSession,
    cidr: str,
    ports: list[int] | None,
    actor: User,
    *,
    allow_loopback: bool = False,
) -> Job:
    try:
        network = validate_network(cidr, allow_loopback=allow_loopback)
        chosen = validate_ports(ports)
    except ScanError as exc:
        raise ValidationFailed(str(exc)) from None
    job = await queue.enqueue(
        db,
        "scan.network",
        {"cidr": str(network), "ports": chosen},
        created_by=actor.id,
        dedupe_key=f"scan:{network}",
        priority=-5,
    )
    if job is None:
        raise ConflictError(f"Für {network} läuft bereits ein Scan.")
    await audit.record(
        db,
        "scan.started",
        actor=actor,
        object_type="network",
        object_id=str(network),
        details={"cidr": str(network), "ports": chosen},
    )
    return job


async def apply_results(db: AsyncSession, results: list[HostResult]) -> dict[str, int]:
    now = clock.utcnow()
    new = known = 0
    for host in results:
        row = None
        if host.mac:
            row = (
                await db.execute(select(NetworkClient).where(NetworkClient.mac == host.mac))
            ).scalar_one_or_none()
        if row is None:
            row = (
                (
                    await db.execute(
                        select(NetworkClient).where(
                            func.host(NetworkClient.address) == host.address,
                            NetworkClient.mac.is_(None),
                        )
                    )
                )
                .scalars()
                .first()
            )
        if row is None:
            row = NetworkClient(mac=host.mac, seen_via="scan", first_seen_at=now)
            db.add(row)
            new += 1
        if host.mac and row.mac is None:
            row.mac = host.mac
        row.address = host.address
        row.hostname = row.hostname or host.hostname
        row.open_ports = host.open_ports
        row.last_seen_at = now
        row.asset_id = await _owner(db, host)
        known += row.asset_id is not None
    await db.flush()
    return {"alive": len(results), "new": new, "known": known}


async def _owner(db: AsyncSession, host: HostResult) -> Any:
    if host.mac:
        owner = (
            await db.execute(
                select(AssetIdentity.asset_id).where(
                    AssetIdentity.kind == IdentityKind.MAC, AssetIdentity.value == host.mac
                )
            )
        ).scalar_one_or_none()
        if owner:
            return owner
    return (
        await db.execute(
            select(Interface.asset_id)
            .join(IpAddress, IpAddress.interface_id == Interface.id)
            .where(func.host(IpAddress.address) == str(ipaddress.ip_address(host.address)))
            .limit(1)
        )
    ).scalar_one_or_none()
