"""Netzwerkgerät per SNMP lesen: System, Schnittstellen, IP-Adressen, MAC-Tabelle, LLDP."""

from __future__ import annotations

import ipaddress
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from nexora.discovery.model import ObservedInterface
from nexora.snmp.client import SnmpError, Value, Walker

Log = Callable[[str, str], Awaitable[None]]

SYS = "1.3.6.1.2.1.1"
SYS_DESCR, SYS_OBJECT_ID, SYS_UPTIME = f"{SYS}.1.0", f"{SYS}.2.0", f"{SYS}.3.0"
SYS_CONTACT, SYS_NAME, SYS_LOCATION = f"{SYS}.4.0", f"{SYS}.5.0", f"{SYS}.6.0"
IF = "1.3.6.1.2.1.2.2.1"
IF_DESCR, IF_TYPE, IF_MTU, IF_SPEED = f"{IF}.2", f"{IF}.3", f"{IF}.4", f"{IF}.5"
IF_PHYS, IF_ADMIN, IF_OPER = f"{IF}.6", f"{IF}.7", f"{IF}.8"
IFX = "1.3.6.1.2.1.31.1.1.1"
IF_NAME, IF_HIGH_SPEED, IF_ALIAS = f"{IFX}.1", f"{IFX}.15", f"{IFX}.18"
IP_AD_IFINDEX, IP_AD_MASK = "1.3.6.1.2.1.4.20.1.2", "1.3.6.1.2.1.4.20.1.3"
BRIDGE_PORT_IFINDEX = "1.3.6.1.2.1.17.1.4.1.2"
FDB_PORT, FDB_STATUS = "1.3.6.1.2.1.17.4.3.1.2", "1.3.6.1.2.1.17.4.3.1.3"
QFDB_PORT, QFDB_STATUS = "1.3.6.1.2.1.17.7.1.2.2.1.2", "1.3.6.1.2.1.17.7.1.2.2.1.3"
QVLAN_FDB_ID = "1.3.6.1.2.1.17.7.1.4.2.1.3"
QVLAN_NAME = "1.3.6.1.2.1.17.7.1.4.3.1.1"
QPVID = "1.3.6.1.2.1.17.7.1.4.5.1.1"
LLDP_LOC_PORT = "1.0.8802.1.1.2.1.3.7.1"
LLDP_REM = "1.0.8802.1.1.2.1.4.1.1"
LLDP_REM_MAN = "1.0.8802.1.1.2.1.4.2.1"

# Schnittstellentypen, die dokumentiert werden (IANAifType)
PORT_TYPES = {6, 7, 62, 69, 71, 117, 161}  # Ethernet-Varianten, WLAN, LAG
VIRTUAL_WITH_IP = {53, 135, 136, 1}  # propVirtual, l2vlan, l3ipvlan, other: nur mit IP
UPLINK_MAC_THRESHOLD = 10
MAX_FDB = 5000


@dataclass
class ObservedLink:
    local_interface: str
    kind: str  # lldp, fdb
    remote_key: str
    remote_name: str | None = None
    remote_port: str | None = None
    remote_description: str | None = None
    remote_mac: str | None = None
    remote_address: str | None = None
    vlan_id: int | None = None
    uplink: bool = False


@dataclass
class SnmpResult:
    facts: dict[str, Any] = field(default_factory=dict)
    hostname: str | None = None
    interfaces: list[ObservedInterface] = field(default_factory=list)
    links: list[ObservedLink] = field(default_factory=list)
    complete: bool = True
    warnings: list[str] = field(default_factory=list)


def text(value: Value, length: int = 255) -> str | None:
    if value is None:
        return None
    raw = value if isinstance(value, bytes) else str(value).encode()
    decoded = raw.decode("utf-8", errors="replace")
    cleaned = "".join(ch if ch.isprintable() else " " for ch in decoded).strip()
    return cleaned[:length] or None


def mac(value: Value) -> str | None:
    if isinstance(value, bytes) and len(value) == 6 and value not in (b"\0" * 6, b"\xff" * 6):
        return ":".join(f"{b:02x}" for b in value)
    if isinstance(value, (bytes, str)):
        candidate = text(value, 40) or ""
        if re.fullmatch(r"([0-9a-fA-F]{2}[:-]){5}[0-9a-fA-F]{2}", candidate):
            return candidate.replace("-", ":").lower()
    return None


def suffix(oid: str, base: str) -> list[int]:
    return [int(p) for p in oid[len(base) + 1 :].split(".") if p.isdigit()]


def by_index(rows: list[tuple[str, Value]], base: str) -> dict[int, Value]:
    result = {}
    for oid, value in rows:
        parts = suffix(oid, base)
        if len(parts) == 1:
            result[parts[0]] = value
    return result


def guess_type(sys_descr: str | None, sys_object_id: str | None) -> str:
    """Grober Vorschlag für den Asset-Typ aus sysDescr (nur Vorschlag im Formular)."""
    descr = (sys_descr or "").lower()
    if any(w in descr for w in ("access point", "unifi ap", "uap", "wireless", "aironet")):
        return "access_point"
    if any(w in descr for w in ("opnsense", "pfsense", "fortigate", "firewall")):
        return "firewall"
    if any(w in descr for w in ("router", "routeros", "edgeos")):
        return "router"
    if any(w in descr for w in ("printer", "laserjet", "drucker")):
        return "printer"
    if any(w in descr for w in ("nas", "synology", "qnap", "truenas")):
        return "nas"
    if any(w in descr for w in ("switch", "procurve", "catalyst", "netgear gs", "tl-sg", "swos")):
        return "switch"
    return "switch" if sys_object_id else "other"


async def identify(walker: Walker) -> dict[str, Any]:
    values = await walker.get([SYS_NAME, SYS_DESCR, SYS_OBJECT_ID])
    descr = text(values.get(SYS_DESCR), 500)
    object_id = values.get(SYS_OBJECT_ID)
    return {
        "sys_name": text(values.get(SYS_NAME), 100),
        "sys_descr": descr,
        "sys_object_id": object_id if isinstance(object_id, str) else None,
        "suggested_type": guess_type(descr, object_id if isinstance(object_id, str) else None),
    }


class SnmpCollector:
    def __init__(self, walker: Walker, log: Log, *, read_fdb: bool = True) -> None:
        self.walker = walker
        self.log = log
        self.read_fdb = read_fdb
        self.result = SnmpResult()

    async def _warn(self, message: str, *, partial: bool) -> None:
        if partial:
            self.result.complete = False
        self.result.warnings.append(message)
        await self.log(message, "warning")

    async def _walk(
        self, oid: str, label: str, *, partial: bool = False
    ) -> list[tuple[str, Value]]:
        try:
            return await self.walker.walk(oid)
        except SnmpError as exc:
            await self._warn(f"{label} nicht lesbar: {exc}", partial=partial)
            return []

    async def collect(self) -> SnmpResult:
        system = await self.walker.get(
            [SYS_DESCR, SYS_OBJECT_ID, SYS_UPTIME, SYS_CONTACT, SYS_NAME, SYS_LOCATION]
        )
        name = text(system.get(SYS_NAME), 253)
        uptime = system.get(SYS_UPTIME)
        object_id = system.get(SYS_OBJECT_ID)
        facts: dict[str, Any] = {
            "snmp.sys_descr": text(system.get(SYS_DESCR), 500),
            "snmp.sys_name": name,
            "snmp.sys_object_id": object_id if isinstance(object_id, str) else None,
            "snmp.location": text(system.get(SYS_LOCATION), 200),
            "snmp.contact": text(system.get(SYS_CONTACT), 200),
            "snmp.uptime_seconds": uptime // 100 if isinstance(uptime, int) else None,
        }
        if name and re.fullmatch(r"[A-Za-z0-9]([A-Za-z0-9.-]{0,251}[A-Za-z0-9])?", name):
            self.result.hostname = name.lower()

        self.result.facts = facts
        if_names = await self._interfaces(facts)
        await self._lldp(if_names)
        if self.read_fdb:
            await self._fdb(if_names)
        self.result.facts = {k: v for k, v in facts.items() if v not in (None, [], {})}
        return self.result

    async def _interfaces(self, facts: dict[str, Any]) -> dict[int, str]:
        descr = by_index(await self._walk(IF_DESCR, "Schnittstellen", partial=True), IF_DESCR)
        types = by_index(await self._walk(IF_TYPE, "Schnittstellentypen"), IF_TYPE)
        mtus = by_index(await self._walk(IF_MTU, "MTU"), IF_MTU)
        speeds = by_index(await self._walk(IF_SPEED, "Geschwindigkeit"), IF_SPEED)
        phys = by_index(await self._walk(IF_PHYS, "MAC-Adressen"), IF_PHYS)
        admin = by_index(await self._walk(IF_ADMIN, "Admin-Status"), IF_ADMIN)
        oper = by_index(await self._walk(IF_OPER, "Link-Status"), IF_OPER)
        names = by_index(await self._walk(IF_NAME, "Schnittstellennamen"), IF_NAME)
        high = by_index(await self._walk(IF_HIGH_SPEED, "Geschwindigkeit (64 Bit)"), IF_HIGH_SPEED)
        aliases = by_index(await self._walk(IF_ALIAS, "Portbeschreibungen"), IF_ALIAS)

        addresses: dict[int, list[str]] = {}
        index_rows = await self._walk(IP_AD_IFINDEX, "IP-Adressen")
        masks = {
            ".".join(map(str, suffix(o, IP_AD_MASK))): v
            for o, v in await self._walk(IP_AD_MASK, "Netzmasken")
        }
        for oid, value in index_rows:
            ip = ".".join(map(str, suffix(oid, IP_AD_IFINDEX)))
            if not isinstance(value, int):
                continue
            mask = masks.get(ip)
            try:
                iface = ipaddress.ip_interface(f"{ip}/{mask}" if isinstance(mask, str) else ip)
            except ValueError:
                continue
            if iface.ip.is_loopback or iface.ip.is_link_local:
                continue
            addresses.setdefault(value, []).append(str(iface))

        pvid = {}
        port_ifindex = by_index(
            await self._walk(BRIDGE_PORT_IFINDEX, "Bridge-Ports"), BRIDGE_PORT_IFINDEX
        )
        for port, vlan in by_index(await self._walk(QPVID, "Port-VLANs"), QPVID).items():
            ifindex = port_ifindex.get(port)
            if isinstance(ifindex, int) and isinstance(vlan, int) and 1 <= vlan <= 4094:
                pvid[ifindex] = vlan
        self._port_ifindex = {p: i for p, i in port_ifindex.items() if isinstance(i, int)}
        vlan_names = {
            str(suffix(o, QVLAN_NAME)[-1]): text(v, 64)
            for o, v in await self._walk(QVLAN_NAME, "VLAN-Namen")
            if suffix(o, QVLAN_NAME)
        }
        if vlan_names:
            facts["snmp.vlans"] = {k: v for k, v in vlan_names.items() if v}

        result: dict[int, str] = {}
        ports = []
        used_names: set[str] = set()
        for index in sorted(descr):
            if_type = types.get(index)
            has_ip = bool(addresses.get(index))
            if not (if_type in PORT_TYPES or (if_type in VIRTUAL_WITH_IP and has_ip)):
                continue
            name = text(names.get(index), 64) or text(descr.get(index), 64) or f"if{index}"
            if name in used_names:
                name = f"{name[:58]}#{index}"
            used_names.add(name)
            result[index] = name
            speed = high.get(index)
            low = speeds.get(index)
            speed_mbps = (
                speed
                if isinstance(speed, int) and speed > 0
                else (low // 1_000_000 if isinstance(low, int) else None)
            )
            mtu = mtus.get(index)
            alias = text(aliases.get(index), 200)
            self.result.interfaces.append(
                ObservedInterface(
                    name=name,
                    mac=mac(phys.get(index)),
                    mtu=mtu if isinstance(mtu, int) and 68 <= mtu <= 65535 else None,
                    vlan_ids=[pvid[index]] if index in pvid else [],
                    description=alias,
                    addresses=addresses.get(index, []),
                )
            )
            ports.append(
                {
                    "name": name,
                    "alias": alias,
                    "admin": {1: "up", 2: "down", 3: "testing"}.get(admin.get(index), "?"),  # type: ignore[arg-type]
                    "oper": {
                        1: "up",
                        2: "down",
                        3: "testing",
                        5: "dormant",
                        7: "lowerLayerDown",
                    }.get(oper.get(index), "?"),  # type: ignore[arg-type]
                    "speed_mbps": speed_mbps,
                }
            )
        facts["snmp.ports"] = ports[:1000]
        return result

    def _local_port(
        self, port_num: int, loc: dict[int, tuple[str | None, str | None]], if_names: dict[int, str]
    ) -> str | None:
        port_id, port_desc = loc.get(port_num, (None, None))
        by_name = {v.lower(): v for v in if_names.values()}
        for candidate in (port_id, port_desc):
            if candidate and candidate.lower() in by_name:
                return by_name[candidate.lower()]
        if port_num in if_names:
            return if_names[port_num]
        ifindex = self._port_ifindex.get(port_num)
        if ifindex is not None and ifindex in if_names:
            return if_names[ifindex]
        return None

    async def _lldp(self, if_names: dict[int, str]) -> None:
        rem = await self._walk(LLDP_REM, "LLDP-Nachbarn")
        if not rem:
            return
        loc: dict[int, tuple[str | None, str | None]] = {}
        for oid, value in await self._walk(LLDP_LOC_PORT, "LLDP-Ports"):
            parts = suffix(oid, LLDP_LOC_PORT)
            if len(parts) == 2:
                column, port = parts
                current = loc.get(port, (None, None))
                if column == 3:
                    loc[port] = (text(value, 64), current[1])
                elif column == 4:
                    loc[port] = (current[0], text(value, 255))
        neighbors: dict[tuple[int, int], dict[int, Value]] = {}
        for oid, value in rem:
            parts = suffix(oid, LLDP_REM)
            if len(parts) == 4:
                column, _, port, rem_index = parts
                neighbors.setdefault((port, rem_index), {})[column] = value
        man: dict[tuple[int, int], str] = {}
        for oid, _ in await self._walk(LLDP_REM_MAN, "LLDP-Managementadressen"):
            parts = suffix(oid, LLDP_REM_MAN)
            # Spalte, TimeMark, Port, Index, Adresstyp, Länge, Adresse …
            if len(parts) >= 10 and parts[4] == 1 and parts[5] == 4:
                man.setdefault((parts[2], parts[3]), ".".join(map(str, parts[6:10])))
        for (port, rem_index), columns in sorted(neighbors.items()):
            local = self._local_port(port, loc, if_names)
            if local is None:
                continue
            chassis_mac = mac(columns.get(5)) if columns.get(4) == 4 else None
            chassis = chassis_mac or text(columns.get(5), 100) or "?"
            port_id = mac(columns.get(7)) if columns.get(6) == 3 else text(columns.get(7), 100)
            self.result.links.append(
                ObservedLink(
                    local_interface=local,
                    kind="lldp",
                    remote_key=f"{chassis}|{port_id or '?'}"[:300],
                    remote_name=text(columns.get(9), 255),
                    remote_port=port_id,
                    remote_description=text(columns.get(10), 500),
                    remote_mac=chassis_mac,
                    remote_address=man.get((port, rem_index)),
                    uplink=True,
                )
            )
        await self.log(f"{len(self.result.links)} LLDP-Nachbarn.", "info")

    async def _fdb(self, if_names: dict[int, str]) -> None:
        entries: list[tuple[str, int, int | None]] = []  # MAC, Bridge-Port, VLAN
        q_rows = await self._walk(QFDB_PORT, "MAC-Tabelle (VLAN)")
        if q_rows:
            status = {
                tuple(suffix(o, QFDB_STATUS)): v for o, v in await self._walk(QFDB_STATUS, "")
            }
            fdb_to_vlan = {}
            for oid, value in await self._walk(QVLAN_FDB_ID, "VLAN-Zuordnung"):
                parts = suffix(oid, QVLAN_FDB_ID)
                if parts and isinstance(value, int):
                    fdb_to_vlan[value] = parts[-1]
            for oid, port in q_rows:
                parts = suffix(oid, QFDB_PORT)
                if len(parts) != 7 or not isinstance(port, int) or port == 0:
                    continue
                if status.get(tuple(parts)) in (4, 5):  # self, mgmt
                    continue
                address = ":".join(f"{b:02x}" for b in parts[1:])
                entries.append((address, port, fdb_to_vlan.get(parts[0], parts[0])))
        else:
            rows = await self._walk(FDB_PORT, "MAC-Tabelle")
            status = {tuple(suffix(o, FDB_STATUS)): v for o, v in await self._walk(FDB_STATUS, "")}
            for oid, port in rows:
                parts = suffix(oid, FDB_PORT)
                if len(parts) != 6 or not isinstance(port, int) or port == 0:
                    continue
                if status.get(tuple(parts)) in (4, 5):
                    continue
                entries.append((":".join(f"{b:02x}" for b in parts), port, None))
        if not entries:
            return
        lldp_ports = {link.local_interface for link in self.result.links}
        per_port: dict[str, list[tuple[str, int | None]]] = {}
        for address, port, vlan in entries:
            ifindex = self._port_ifindex.get(port, port)
            local = if_names.get(ifindex)
            if local is not None:
                per_port.setdefault(local, []).append((address, vlan))
        count = 0
        for local, macs in sorted(per_port.items()):
            uplink = local in lldp_ports or len({m for m, _ in macs}) > UPLINK_MAC_THRESHOLD
            if uplink:
                continue  # Über Uplinks sieht man das halbe Netz: nicht als Anschluss werten
            for address, vlan in macs:
                if count >= MAX_FDB:
                    await self._warn("MAC-Tabelle gekürzt (zu viele Einträge).", partial=False)
                    return
                self.result.links.append(
                    ObservedLink(
                        local_interface=local,
                        kind="fdb",
                        remote_key=address,
                        remote_mac=address,
                        vlan_id=vlan,
                    )
                )
                count += 1
        self.result.facts["snmp.fdb_entries"] = len(entries)
        await self.log(f"MAC-Tabelle: {len(entries)} Einträge, {count} an Endgeräte-Ports.", "info")
