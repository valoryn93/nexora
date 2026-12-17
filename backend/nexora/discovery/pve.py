"""Proxmox VE: Knoten, Netzwerk, VMs und Container lesen (Token mit PVEAuditor)."""

from __future__ import annotations

import contextlib
import ipaddress
import logging
import re
from collections.abc import Awaitable, Callable
from typing import Any

from nexora.discovery.http import ApiClient, ApiError, DiscoveryError, PermissionMissing
from nexora.discovery.model import CollectionResult, Observation, ObservedInterface

logger = logging.getLogger("nexora.discovery")

DEFAULT_PORT = 8006
_MAC_RE = re.compile(r"^([0-9A-Fa-f]{2}[:-]){5}[0-9A-Fa-f]{2}$")
_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,62}$")
_MIB = 1024 * 1024

Log = Callable[[str, str], Awaitable[None]]


def authorization_header(token_id: str, secret: str) -> str:
    return f"PVEAPIToken={token_id}={secret}"


def safe_name(value: Any, fallback: str) -> str:
    text = str(value or "").strip()
    return text[:100] if text else fallback


def scope_slug(value: str) -> str:
    slug = re.sub(r"[^a-z0-9._-]", "-", value.lower()).strip("-")
    return slug[:60] or "pve"


def parse_options(value: Any) -> dict[str, str]:
    """Zerlegt ``key=value,key=value`` aus der Proxmox-Konfiguration."""
    result: dict[str, str] = {}
    if not isinstance(value, str):
        return result
    for part in value.split(","):
        key, sep, val = part.partition("=")
        if sep:
            result[key.strip()] = val.strip()
        elif key.strip():
            result[key.strip()] = ""
    return result


def normalize_mac(value: str | None) -> str | None:
    if value and _MAC_RE.match(value):
        return value.replace("-", ":").lower()
    return None


def usable_address(value: str | None) -> str | None:
    """Liefert ``adresse/präfix`` für dokumentierbare Adressen, sonst ``None``."""
    if not value or value in ("dhcp", "manual", "auto"):
        return None
    try:
        iface = ipaddress.ip_interface(value.strip())
    except ValueError:
        return None
    ip = iface.ip
    if ip.is_loopback or ip.is_link_local or ip.is_multicast or ip.is_unspecified:
        return None
    return str(iface)


def _vlans(options: dict[str, str]) -> list[int]:
    vlans: set[int] = set()
    for raw in [options.get("tag", ""), *options.get("trunks", "").split(";")]:
        if raw.isdigit() and 1 <= int(raw) <= 4094:
            vlans.add(int(raw))
    return sorted(vlans)


def _mtu(value: Any) -> int | None:
    try:
        mtu = int(value)
    except (TypeError, ValueError):
        return None
    return mtu if 68 <= mtu <= 65535 else None


def _int(value: Any) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _tags(value: Any) -> list[str]:
    if not isinstance(value, str):
        return []
    return sorted({t for t in re.split(r"[;,\s]+", value) if t})


def config_gateway(config: dict[str, Any], kind: str) -> str | None:
    """Standard-Gateway aus der Konfiguration (LXC: netN gw=, VM: Cloud-Init ipconfigN gw=)."""
    pattern = r"net\d{1,2}" if kind == "lxc" else r"ipconfig\d{1,2}"
    keys = sorted(
        (k for k in config if re.fullmatch(pattern, k)), key=lambda k: int(re.sub(r"\D", "", k))
    )
    for key in keys:
        gateway = parse_options(config[key]).get("gw")
        if gateway:
            try:
                return str(ipaddress.ip_address(gateway))
            except ValueError:
                continue
    return None


def config_nameservers(config: dict[str, Any]) -> list[str]:
    result = []
    for raw in str(config.get("nameserver") or "").replace(",", " ").split():
        try:
            result.append(str(ipaddress.ip_address(raw)))
        except ValueError:
            continue
    return list(dict.fromkeys(result))[:6]


def _net_keys(config: dict[str, Any]) -> list[str]:
    keys = [k for k in config if re.fullmatch(r"net\d{1,2}", k)]
    return sorted(keys, key=lambda k: int(k[3:]))


# ------------------------------------------------------------------ Gäste


def qemu_interfaces(config: dict[str, Any]) -> list[ObservedInterface]:
    interfaces = []
    for key in _net_keys(config):
        options = parse_options(config[key])
        mac = None
        for model in ("virtio", "e1000", "e1000e", "rtl8139", "vmxnet3", "ne2k_pci", "pcnet"):
            if model in options:
                mac = normalize_mac(options[model])
                break
        mac = mac or normalize_mac(options.get("macaddr"))
        interfaces.append(
            ObservedInterface(
                name=key,
                mac=mac,
                bridge=options.get("bridge") or None,
                vlan_ids=_vlans(options),
                mtu=_mtu(options.get("mtu")),
            )
        )
    return interfaces


def lxc_interfaces(config: dict[str, Any]) -> list[ObservedInterface]:
    interfaces = []
    for key in _net_keys(config):
        options = parse_options(config[key])
        name = options.get("name") or key
        if not _NAME_RE.match(name):
            name = key
        addresses = [
            a for a in (usable_address(options.get("ip")), usable_address(options.get("ip6"))) if a
        ]
        interfaces.append(
            ObservedInterface(
                name=name,
                mac=normalize_mac(options.get("hwaddr")),
                bridge=options.get("bridge") or None,
                vlan_ids=_vlans(options),
                mtu=_mtu(options.get("mtu")),
                description=key if name != key else None,
                addresses=addresses,
            )
        )
    return interfaces


def merge_live_addresses(
    interfaces: list[ObservedInterface], live: list[dict[str, Any]], *, by: str
) -> None:
    """Ergänzt Adressen aus dem laufenden System (LXC-Interfaces oder Gast-Agent).

    ``by`` ist ``"name"`` (LXC) oder ``"mac"`` (Gast-Agent). Nur Schnittstellen, die
    in der Konfiguration stehen, werden ergänzt; interne Schnittstellen des Gasts
    (Docker-Bridges usw.) bleiben außen vor.
    """
    for entry in live:
        if not isinstance(entry, dict):
            continue
        if by == "mac":
            mac = normalize_mac(entry.get("hardware-address"))
            target = next((i for i in interfaces if mac and i.mac == mac), None)
        else:
            target = next((i for i in interfaces if i.name == entry.get("name")), None)
            mac = normalize_mac(entry.get("hwaddr"))
            if target is not None and target.mac is None and mac:
                target.mac = mac
        if target is None:
            continue
        candidates: list[str] = []
        for key in ("inet", "inet6"):
            value = entry.get(key)
            if isinstance(value, str):
                candidates.extend(value.split())
        for item in entry.get("ip-addresses") or []:
            if isinstance(item, dict) and item.get("ip-address") is not None:
                candidates.append(f"{item['ip-address']}/{item.get('prefix', '')}".rstrip("/"))
        for raw in candidates:
            address = usable_address(raw)
            if address and address not in target.addresses:
                target.addresses.append(address)


# ------------------------------------------------------------------ Collector


class PveCollector:
    def __init__(self, client: ApiClient, log: Log) -> None:
        self.client = client
        self.log = log
        self.complete = True
        self.warnings: list[str] = []
        self._agent_denied = False

    async def _warn(self, message: str, *, partial: bool) -> None:
        if partial:
            self.complete = False
        self.warnings.append(message)
        await self.log(message, "warning")

    async def collect(self) -> CollectionResult:
        version = await self.client.get("/api2/json/version")
        nodes = await self.client.get("/api2/json/nodes")
        if not isinstance(nodes, list):
            raise DiscoveryError("Unerwartete Knotenliste.")
        scope = await self._scope(nodes)
        prefix = f"pve:{scope}:"
        await self.log(
            f"Proxmox VE {version.get('version', '?') if isinstance(version, dict) else '?'}, "
            f"Bereich „{scope}“, {len(nodes)} Knoten.",
            "info",
        )
        observations: list[Observation] = []
        for node in sorted(nodes, key=lambda n: str(n.get("node", ""))):
            name = str(node.get("node", ""))
            if not _NAME_RE.match(name):
                await self._warn(
                    f"Knoten mit ungültigem Namen übersprungen: {name!r}", partial=True
                )
                continue
            node_key = f"{prefix}node:{name}"
            if node.get("status") != "online":
                await self._warn(
                    f"Knoten {name} ist nicht online; Gäste nicht gelesen.", partial=True
                )
                observations.append(
                    Observation(
                        external_key=node_key,
                        asset_type="pve_node",
                        name=name,
                        hostname=name,
                        facts={"pve.status": node.get("status")},
                    )
                )
                continue
            observations.append(await self._node(name, node_key))
            for kind in ("qemu", "lxc"):
                observations.extend(await self._guests(name, node_key, prefix, kind))
        return CollectionResult(
            scope_prefix=prefix,
            observations=observations,
            complete=self.complete,
            warnings=self.warnings,
        )

    async def _scope(self, nodes: list[dict[str, Any]]) -> str:
        try:
            status = await self.client.get("/api2/json/cluster/status")
        except ApiError:
            status = []
        for entry in status if isinstance(status, list) else []:
            if isinstance(entry, dict) and entry.get("type") == "cluster" and entry.get("name"):
                return scope_slug(str(entry["name"]))
        names = sorted(str(n.get("node", "")) for n in nodes if n.get("node"))
        if not names:
            raise DiscoveryError("Keine Knoten gefunden.")
        return scope_slug(names[0])

    async def _node(self, name: str, key: str) -> Observation:
        facts: dict[str, Any] = {"pve.status": "online"}
        try:
            status = await self.client.get(f"/api2/json/nodes/{name}/status")
        except ApiError as exc:
            await self._warn(f"Status von Knoten {name} nicht lesbar: {exc}", partial=False)
            status = {}
        if isinstance(status, dict):
            cpu = status.get("cpuinfo") or {}
            memory = status.get("memory") or {}
            facts.update(
                {
                    "pve.version": status.get("pveversion"),
                    "os.kernel": status.get("kversion"),
                    "cpu.model": cpu.get("model"),
                    "cpu.cores": _int(cpu.get("cpus")),
                    "cpu.sockets": _int(cpu.get("sockets")),
                    "memory.bytes": _int(memory.get("total")),
                }
            )
        interfaces: list[ObservedInterface] = []
        try:
            network = await self.client.get(f"/api2/json/nodes/{name}/network")
        except ApiError as exc:
            await self._warn(f"Netzwerk von Knoten {name} nicht lesbar: {exc}", partial=False)
            network = []
        entries = [e for e in network if isinstance(e, dict)] if isinstance(network, list) else []
        member_of: dict[str, str] = {}
        for entry in entries:
            for port in str(entry.get("bridge_ports") or "").split():
                member_of[port] = str(entry.get("iface"))
        # Standard-Gateway des Hosts (Feld „gateway“ an der Schnittstelle, meist vmbr0)
        for entry in entries:
            gateway = entry.get("gateway")
            if gateway and "pve.gateway" not in facts:
                with contextlib.suppress(ValueError):
                    facts["pve.gateway"] = str(ipaddress.ip_address(str(gateway)))
        # DNS-Server des Hosts; LXC ohne eigenen Eintrag übernehmen diese
        try:
            dns = await self.client.get(f"/api2/json/nodes/{name}/dns")
        except ApiError as exc:
            await self._warn(f"DNS von Knoten {name} nicht lesbar: {exc}", partial=False)
            dns = {}
        if isinstance(dns, dict):
            servers = config_nameservers(
                {"nameserver": " ".join(str(dns.get(k) or "") for k in ("dns1", "dns2", "dns3"))}
            )
            if servers:
                facts["pve.nameserver"] = servers
        for entry in sorted(entries, key=lambda e: str(e.get("iface", ""))):
            iface = str(entry.get("iface", ""))
            if iface == "lo" or not _NAME_RE.match(iface):
                continue
            addresses = [
                a
                for a in (usable_address(entry.get("cidr")), usable_address(entry.get("cidr6")))
                if a
            ]
            vlan = _int(entry.get("vlan-id"))
            comment = str(entry.get("comments") or "").strip()[:200] or None
            interfaces.append(
                ObservedInterface(
                    name=iface,
                    bridge=member_of.get(iface),
                    vlan_ids=[vlan] if vlan and 1 <= vlan <= 4094 else [],
                    mtu=_mtu(entry.get("mtu")),
                    description=comment,
                    addresses=addresses,
                )
            )
        return Observation(
            external_key=key,
            asset_type="pve_node",
            name=name,
            hostname=name,
            interfaces=interfaces,
            facts={k: v for k, v in facts.items() if v is not None},
        )

    async def _guests(self, node: str, node_key: str, prefix: str, kind: str) -> list[Observation]:
        label = "VMs" if kind == "qemu" else "Container"
        try:
            items = await self.client.get(f"/api2/json/nodes/{node}/{kind}")
        except ApiError as exc:
            await self._warn(f"{label} auf {node} nicht lesbar: {exc}", partial=True)
            return []
        result = []
        skipped_templates = 0
        for item in items if isinstance(items, list) else []:
            vmid = _int(item.get("vmid"))
            if vmid is None or not 100 <= vmid <= 999_999_999:
                continue
            if str(item.get("template", "0")) in ("1", "True", "true"):
                skipped_templates += 1
                continue
            try:
                result.append(await self._guest(node, node_key, prefix, kind, vmid, item))
            except ApiError as exc:
                await self._warn(
                    f"{label[:-1] if kind == 'qemu' else 'Container'} {vmid} nicht lesbar: {exc}",
                    partial=True,
                )
        if skipped_templates:
            await self.log(f"{skipped_templates} Vorlage(n) auf {node} übersprungen.", "info")
        return result

    async def _guest(
        self, node: str, node_key: str, prefix: str, kind: str, vmid: int, item: dict[str, Any]
    ) -> Observation:
        config = await self.client.get(f"/api2/json/nodes/{node}/{kind}/{vmid}/config")
        if not isinstance(config, dict):
            config = {}
        running = item.get("status") == "running"
        short = "vm" if kind == "qemu" else "lxc"
        facts: dict[str, Any] = {
            "pve.vmid": vmid,
            "pve.node": node,
            "pve.status": item.get("status"),
            "pve.tags": _tags(config.get("tags") or item.get("tags")),
            "pve.onboot": str(config.get("onboot", "0")) == "1",
            "os.type": config.get("ostype"),
            "memory.bytes": (_int(config.get("memory")) or 0) * _MIB or _int(item.get("maxmem")),
            "disk.bytes": _int(item.get("maxdisk")),
            "pve.gateway": config_gateway(config, "lxc" if kind == "lxc" else "qemu"),
            "pve.nameserver": config_nameservers(config) or None,
        }
        if kind == "qemu":
            cores = (_int(config.get("cores")) or 1) * (_int(config.get("sockets")) or 1)
            agent = parse_options(config.get("agent"))
            agent_enabled = config.get("agent") is not None and (
                str(config.get("agent")).split(",")[0] in ("1", "enabled=1")
                or agent.get("enabled") == "1"
            )
            facts.update({"cpu.cores": cores, "pve.agent": agent_enabled})
            interfaces = qemu_interfaces(config)
            hostname = None
            if running and agent_enabled and not self._agent_denied:
                await self._agent_addresses(node, vmid, interfaces)
        else:
            facts.update(
                {
                    "cpu.cores": _int(config.get("cores")) or _int(item.get("cpus")),
                    "pve.unprivileged": str(config.get("unprivileged", "0")) == "1",
                }
            )
            interfaces = lxc_interfaces(config)
            hostname = str(config.get("hostname") or "").strip().lower() or None
            if running:
                try:
                    live = await self.client.get(f"/api2/json/nodes/{node}/lxc/{vmid}/interfaces")
                except ApiError:
                    live = []
                if isinstance(live, list):
                    merge_live_addresses(interfaces, live, by="name")
        name = safe_name(
            config.get("name") or config.get("hostname") or item.get("name"), f"{short}-{vmid}"
        )
        return Observation(
            external_key=f"{prefix}{short}:{vmid}",
            asset_type=short,
            name=name,
            hostname=hostname,
            parent_key=node_key,
            interfaces=interfaces,
            facts={k: v for k, v in facts.items() if v is not None},
        )

    async def _agent_addresses(
        self, node: str, vmid: int, interfaces: list[ObservedInterface]
    ) -> None:
        try:
            data = await self.client.get(
                f"/api2/json/nodes/{node}/qemu/{vmid}/agent/network-get-interfaces"
            )
        except PermissionMissing:
            self._agent_denied = True
            await self._warn(
                "Gast-Agent nicht abfragbar (Recht VM.GuestAgent.Audit bzw. VM.Monitor fehlt); "
                "IP-Adressen von VMs werden nicht gelesen.",
                partial=False,
            )
            return
        except ApiError:
            # Agent nicht gestartet oder nicht installiert: kein Fehler der Discovery
            return
        result = data.get("result") if isinstance(data, dict) else None
        if isinstance(result, list):
            merge_live_addresses(interfaces, result, by="mac")
