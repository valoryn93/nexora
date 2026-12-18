"""OPNsense (nur lesend): Schnittstellen mit VLANs, Netze, DHCP-Leases und ARP-Tabelle.

Die API-Endpunkte unterscheiden sich je nach OPNsense-Version und DHCP-Dienst
(Dnsmasq, Kea, ISC). Der Collector probiert die bekannten Endpunkte nacheinander;
fehlende Endpunkte (404) oder Rechte (403) führen zu einem Hinweis, nicht zum Abbruch.
"""

from __future__ import annotations

import base64
import ipaddress
import re
from collections.abc import Awaitable, Callable
from typing import Any

from nexora.discovery.http import ApiClient, ApiError, DiscoveryError, PermissionMissing
from nexora.discovery.model import (
    CollectionResult,
    Observation,
    ObservedClient,
    ObservedInterface,
    ObservedNetwork,
)

DEFAULT_PORT = 443
PATH_PREFIX = "/api/"
_MAC_RE = re.compile(r"^([0-9a-f]{2}:){5}[0-9a-f]{2}$")
_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,63}$")
_HOST_RE = re.compile(r"^[A-Za-z0-9]([A-Za-z0-9.-]{0,251}[A-Za-z0-9])?$")

VERSION_PATHS = ("/api/core/firmware/info", "/api/core/firmware/status")
INTERFACES_PATH = "/api/interfaces/overview/interfaces_info"
# Ältere OPNsense-Versionen (vor 24.1) kennen die Übersicht nicht (404): Ersatz über die
# Diagnose-API. Die Antwort ist ein Objekt je Schnittstelle (Schlüssel = Gerätename).
LEGACY_INTERFACE_PATHS = (
    "/api/diagnostics/interface/getInterfaceConfig",
    "/api/diagnostics/interface/get_interface_config",
)
LEGACY_NAMES_PATH = "/api/diagnostics/interface/getInterfaceNames"
ARP_PATH = "/api/diagnostics/interface/get_arp"
# Reihenfolge: Dnsmasq (ab 25.1 Standard), Kea, ISC
LEASE_PATHS = (
    ("/api/dnsmasq/leases/search", "Dnsmasq"),
    ("/api/kea/leases4/search", "Kea"),
    ("/api/dhcpv4/leases/search_lease", "ISC-DHCP"),
)

Log = Callable[[str, str], Awaitable[None]]


def authorization_header(key: str, secret: str) -> str:
    token = base64.b64encode(f"{key}:{secret}".encode()).decode("ascii")
    return f"Basic {token}"


def normalize_mac(value: Any) -> str | None:
    text = str(value or "").strip().lower().replace("-", ":")
    if _MAC_RE.match(text) and text not in ("00:00:00:00:00:00", "ff:ff:ff:ff:ff:ff"):
        return text
    return None


def _ip(value: Any) -> str | None:
    try:
        ip = ipaddress.ip_address(str(value or "").strip().split("%", 1)[0])
    except ValueError:
        return None
    if ip.is_loopback or ip.is_link_local or ip.is_multicast or ip.is_unspecified:
        return None
    return str(ip)


def _hostname(value: Any) -> str | None:
    text = str(value or "").strip().rstrip(".").lower()
    if not text or text in ("*", "?") or not _HOST_RE.match(text):
        return None
    return text[:253]


def _text(value: Any, length: int) -> str | None:
    text = str(value or "").strip()
    return text[:length] or None


def _rows(data: Any) -> list[dict[str, Any]]:
    if isinstance(data, dict):
        data = data.get("rows", data.get("data", []))
    return [r for r in data if isinstance(r, dict)] if isinstance(data, list) else []


def interface_addresses(entry: dict[str, Any]) -> list[str]:
    """IPv4/IPv6 einer Schnittstelle aus interfaces_info (verschiedene Formate)."""
    result: list[str] = []
    for key in ("ipv4", "ipv6"):
        items = entry.get(key) or []
        if isinstance(items, (dict, str)):
            items = [items]
        for item in items:
            if isinstance(item, str):
                raw, bits = item, None
            elif isinstance(item, dict):
                raw = str(item.get("ipaddr") or item.get("address") or "")
                bits = item.get("subnetbits") or item.get("prefixlen")
            else:
                continue
            if "/" not in raw and bits is not None:
                raw = f"{raw}/{bits}"
            try:
                iface = ipaddress.ip_interface(raw.split("%", 1)[0])
            except ValueError:
                continue
            ip = iface.ip
            if ip.is_loopback or ip.is_link_local or ip.is_multicast:
                continue
            text = str(iface)
            if text not in result:
                result.append(text)
    return result


def _vlan(entry: dict[str, Any]) -> int | None:
    for key in ("vlan_tag", "vlan", "tag"):
        value = entry.get(key)
        if isinstance(value, dict):
            value = value.get("tag")
        if isinstance(value, (int, str)) and str(value).isdigit() and 1 <= int(value) <= 4094:
            return int(value)
    device = str(entry.get("device") or "")
    match = re.search(r"(?:vlan0?\.|\.)(\d{1,4})$", device)
    if match and 1 <= int(match.group(1)) <= 4094:
        return int(match.group(1))
    return None


class OpnsenseCollector:
    def __init__(self, client: ApiClient, log: Log) -> None:
        self.client = client
        self.log = log
        self.complete = True
        self.warnings: list[str] = []

    async def _warn(self, message: str, *, partial: bool) -> None:
        if partial:
            self.complete = False
        self.warnings.append(message)
        await self.log(message, "warning")

    async def _optional(self, path: str, label: str, *, partial: bool) -> Any:
        try:
            return await self.client.get(path, raw=True)
        except PermissionMissing:
            await self._warn(f"{label}: Recht fehlt ({path}).", partial=partial)
        except ApiError as exc:
            if exc.status == 401:
                raise
            if exc.status != 404:
                await self._warn(f"{label} nicht lesbar: {exc}", partial=partial)
        return None

    async def _legacy_interfaces(self) -> list[dict[str, Any]] | None:
        """Schnittstellen älterer OPNsense-Versionen aus der Diagnose-API (oder None)."""
        config: Any = None
        for path in LEGACY_INTERFACE_PATHS:
            config = await self._optional(path, "Schnittstellen (ältere API)", partial=True)
            if isinstance(config, dict) and config:
                break
        if not isinstance(config, dict) or not config:
            return None
        names = await self._optional(LEGACY_NAMES_PATH, "Schnittstellennamen", partial=False)
        by_device: dict[str, str] = {}
        if isinstance(names, dict):
            for key, value in names.items():
                if not isinstance(value, str):
                    continue
                # Je nach Version Gerät → Beschreibung oder Beschreibung → Gerät.
                if str(key) in config:
                    by_device[str(key)] = value
                elif value in config:
                    by_device.setdefault(value, str(key))
        rows: list[dict[str, Any]] = []
        for device, entry in config.items():
            if not isinstance(entry, dict):
                continue
            row = dict(entry)
            row.setdefault("device", str(device))
            if not row.get("description") and device in by_device:
                row["description"] = by_device[device]
            rows.append(row)
        return rows

    async def collect(self) -> CollectionResult:
        host = self.client.endpoint.host
        prefix = f"opnsense:{host}:"
        facts: dict[str, Any] = {}
        for path in VERSION_PATHS:
            info = await self._optional(path, "Version", partial=False)
            if isinstance(info, dict):
                version = info.get("product_version") or (info.get("product") or {}).get(
                    "product_version"
                )
                if version:
                    facts["opnsense.version"] = _text(version, 50)
                    break

        data = await self._optional(INTERFACES_PATH, "Schnittstellen", partial=True)
        rows = _rows(data) if data is not None else await self._legacy_interfaces()
        if rows is None:
            raise DiscoveryError(
                "Die Schnittstellen der OPNsense sind nicht lesbar: weder die Übersicht "
                "(ab OPNsense 24.1) noch die ältere Diagnose-API antworten. Ein 404 heißt, "
                "dass der Endpunkt in dieser Version fehlt; ein 403, dass dem API-Benutzer "
                "das Recht fehlt (steht dann als Hinweis im Protokoll)."
            )
        interfaces: list[ObservedInterface] = []
        networks: list[ObservedNetwork] = []
        for entry in rows:
            device = str(entry.get("device") or entry.get("identifier") or "")
            if not _NAME_RE.match(device) or device.startswith(("lo", "enc", "pflog", "pfsync")):
                continue
            description = _text(entry.get("description") or entry.get("identifier"), 200)
            addresses = interface_addresses(entry)
            vlan = _vlan(entry)
            interfaces.append(
                ObservedInterface(
                    name=device,
                    mac=normalize_mac(entry.get("macaddr") or entry.get("macaddr_hw")),
                    mtu=int(entry["mtu"])
                    if str(entry.get("mtu", "")).isdigit() and 68 <= int(entry["mtu"]) <= 65535
                    else None,
                    vlan_ids=[vlan] if vlan else [],
                    description=description,
                    addresses=addresses,
                )
            )
            for address in addresses:
                iface = ipaddress.ip_interface(address)
                if iface.version != 4 or iface.network.prefixlen >= 31:
                    continue
                networks.append(
                    ObservedNetwork(
                        cidr=str(iface.network),
                        name=(description or device)[:100],
                        vlan_id=vlan,
                        gateway=str(iface.ip),
                    )
                )
        facts["opnsense.interfaces"] = len(interfaces)

        clients: dict[str, ObservedClient] = {}
        arp = await self._optional(ARP_PATH, "ARP-Tabelle", partial=False)
        for row in _rows(arp) if arp is not None else []:
            mac = normalize_mac(row.get("mac"))
            if mac is None or row.get("expired") is True:
                continue
            clients[mac] = ObservedClient(
                mac=mac,
                address=_ip(row.get("ip")),
                hostname=_hostname(row.get("hostname")),
                vendor=_text(row.get("manufacturer"), 200),
                interface=_text(row.get("intf_description") or row.get("intf"), 100),
                seen_via="arp",
            )
        lease_source = None
        for path, label in LEASE_PATHS:
            leases = await self._optional(path, f"DHCP-Leases ({label})", partial=False)
            if leases is None:
                continue
            lease_source = label
            for row in _rows(leases):
                mac = normalize_mac(row.get("hwaddr") or row.get("mac"))
                if mac is None:
                    continue
                static = str(row.get("type", "")).lower() == "static" or row.get("is_reserved") in (
                    True,
                    "1",
                    1,
                )
                existing = clients.get(mac)
                clients[mac] = ObservedClient(
                    mac=mac,
                    address=_ip(row.get("address")) or (existing.address if existing else None),
                    hostname=_hostname(row.get("hostname") or row.get("client-hostname"))
                    or (existing.hostname if existing else None),
                    vendor=(existing.vendor if existing else None)
                    or _text(row.get("man") or row.get("manufacturer"), 200),
                    interface=_text(row.get("if_descr") or row.get("if"), 100)
                    or (existing.interface if existing else None),
                    seen_via="dhcp-static" if static else "dhcp-dynamic",
                )
            break
        if lease_source:
            facts["opnsense.dhcp"] = lease_source
        await self.log(
            f"OPNsense {facts.get('opnsense.version', '?')}: {len(interfaces)} Schnittstellen, "
            f"{len(networks)} Netze, {len(clients)} Geräte aus DHCP/ARP.",
            "info",
        )
        observation = Observation(
            external_key=f"{prefix}host",
            asset_type="firewall",
            name=f"OPNsense {host}"[:100],
            interfaces=interfaces,
            facts=facts,
            match_addresses=[host] + [a.split("/")[0] for i in interfaces for a in i.addresses],
        )
        unique_networks = {n.cidr: n for n in networks}
        return CollectionResult(
            scope_prefix=prefix,
            observations=[observation],
            complete=self.complete,
            warnings=self.warnings,
            networks=list(unique_networks.values()),
            clients=list(clients.values())[:5000],
        )
