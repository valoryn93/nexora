"""TCP-Connect-Scan eines privaten Netzbereichs.

Ein Host gilt als erreichbar, wenn mindestens ein Port die Verbindung annimmt
oder aktiv ablehnt (RST). Hosts, die alles verwerfen, bleiben unsichtbar. Die MAC
liefert der ARP-Cache des eigenen Systems, sofern der Host im selben Segment liegt.
"""

from __future__ import annotations

import asyncio
import contextlib
import errno
import ipaddress
import re
import socket
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path

from nexora.discovery.http import AddressNotAllowed, check_address

DEFAULT_PORTS = (
    21,
    22,
    23,
    25,
    53,
    80,
    139,
    443,
    445,
    631,
    1883,
    3389,
    5000,
    5900,
    8006,
    8007,
    8080,
    8123,
    8443,
    9100,
)
MIN_PREFIX_V4 = 22  # höchstens 1022 Hosts je Scan
ARP_TABLE = Path("/proc/net/arp")

Progress = Callable[[int, int], Awaitable[None]]


class ScanError(Exception):
    pass


@dataclass
class HostResult:
    address: str
    open_ports: list[int] = field(default_factory=list)
    hostname: str | None = None
    mac: str | None = None


def validate_network(cidr: str, *, allow_loopback: bool = False) -> ipaddress.IPv4Network:
    try:
        network = ipaddress.ip_network(cidr.strip(), strict=False)
    except ValueError:
        raise ScanError("Ungültiges Netz. Beispielformat: 192.168.10.0/24.") from None
    if not isinstance(network, ipaddress.IPv4Network):
        raise ScanError("Gescannt werden nur IPv4-Netze.")
    if network.prefixlen < MIN_PREFIX_V4:
        raise ScanError(f"Das Netz ist zu groß (höchstens /{MIN_PREFIX_V4}, 1022 Adressen).")
    loopback_ok = allow_loopback and network.network_address.is_loopback
    if not (network.is_private or loopback_ok) or network.is_link_local:
        raise ScanError("Gescannt werden nur private Netze (RFC 1918 bzw. CGNAT).")
    try:
        check_address(str(network.network_address), allow_loopback=allow_loopback)
    except AddressNotAllowed as exc:
        raise ScanError(str(exc)) from None
    return network


def validate_ports(ports: list[int] | None) -> list[int]:
    chosen = sorted(set(ports or DEFAULT_PORTS))
    if not chosen or len(chosen) > 100 or any(not 1 <= p <= 65535 for p in chosen):
        raise ScanError("Zwischen 1 und 100 Ports im Bereich 1–65535 angeben.")
    return chosen


async def probe_port(address: str, port: int, limit: float) -> str:
    """'open', 'closed' (aktiv abgelehnt) oder 'filtered'."""
    try:
        _, writer = await asyncio.wait_for(asyncio.open_connection(address, port), limit)
    except ConnectionRefusedError:
        return "closed"
    except (TimeoutError, OSError) as exc:
        if isinstance(exc, OSError) and exc.errno == errno.ECONNREFUSED:
            return "closed"
        return "filtered"
    writer.close()
    with contextlib.suppress(TimeoutError, OSError):
        await asyncio.wait_for(writer.wait_closed(), 1)
    return "open"


def read_arp(path: Path = ARP_TABLE) -> dict[str, str]:
    """IP → MAC aus dem ARP-Cache des eigenen Systems (für jeden Benutzer lesbar)."""
    result: dict[str, str] = {}
    try:
        lines = path.read_text(encoding="ascii", errors="replace").splitlines()[1:]
    except OSError:
        return result
    for line in lines:
        parts = line.split()
        if len(parts) >= 4 and parts[2] != "0x0":
            mac = parts[3].lower()
            if re.fullmatch(r"([0-9a-f]{2}:){5}[0-9a-f]{2}", mac) and mac != "00:00:00:00:00:00":
                result[parts[0]] = mac
    return result


async def reverse_dns(address: str, limit: float = 1.0) -> str | None:
    loop = asyncio.get_running_loop()
    try:
        name, _ = await asyncio.wait_for(loop.getnameinfo((address, 0), socket.NI_NAMEREQD), limit)
    except (TimeoutError, OSError):
        return None
    name = name.rstrip(".").lower()
    return name if re.fullmatch(r"[a-z0-9]([a-z0-9.-]{0,251}[a-z0-9])?", name) else None


async def scan(
    network: ipaddress.IPv4Network,
    ports: list[int],
    *,
    port_timeout: float = 0.8,
    concurrency: int = 256,
    progress: Progress | None = None,
    arp_path: Path = ARP_TABLE,
) -> list[HostResult]:
    hosts = [str(h) for h in network.hosts()] or [str(network.network_address)]
    semaphore = asyncio.Semaphore(concurrency)
    states: dict[str, dict[int, str]] = {h: {} for h in hosts}

    async def one(address: str, port: int) -> None:
        async with semaphore:
            states[address][port] = await probe_port(address, port, port_timeout)

    done = 0
    batch = 32
    for start in range(0, len(hosts), batch):
        chunk = hosts[start : start + batch]
        await asyncio.gather(*(one(h, p) for h in chunk for p in ports))
        done += len(chunk)
        if progress:
            await progress(done, len(hosts))

    alive = [
        HostResult(address=h, open_ports=sorted(p for p, s in states[h].items() if s == "open"))
        for h in hosts
        if any(s in ("open", "closed") for s in states[h].values())
    ]
    arp = read_arp(arp_path)
    names = await asyncio.gather(*(reverse_dns(r.address) for r in alive))
    for result, name in zip(alive, names, strict=True):
        result.hostname = name
        result.mac = arp.get(result.address)
    return alive
