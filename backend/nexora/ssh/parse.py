"""Auswertung der Befehlsausgaben eines Debian-Systems.

Alle Parser sind tolerant gegenüber unerwarteten Zeilen (werden übersprungen) und
begrenzen Längen, damit fremde Daten die Datenbank nicht sprengen.
"""

from __future__ import annotations

import ipaddress
import json
import re
from dataclasses import dataclass, field
from typing import Any

_PACKAGE_RE = re.compile(r"^[a-z0-9][a-z0-9+.-]{0,127}$")
_UNIT_RE = re.compile(r"^[A-Za-z0-9:_.@\\-]{1,200}\.service$")
_IFACE_SKIP = re.compile(
    r"^(lo|ifb\d*|dummy\d*|docker\d*|br-[0-9a-f]+|veth.*|virbr\d*|tap.*|fwbr.*|fwpr.*|fwln.*|cni.*|flannel.*|kube.*)$"
)


def _clip(value: Any, length: int) -> str:
    return str(value or "").strip()[:length]


def os_release(text: str) -> dict[str, str]:
    result: dict[str, str] = {}
    for line in text.splitlines():
        key, sep, value = line.partition("=")
        if sep and re.fullmatch(r"[A-Z_]{1,40}", key):
            result[key] = value.strip().strip('"').strip("'")[:200]
    return result


def meminfo_total(text: str) -> int | None:
    match = re.search(r"^MemTotal:\s+(\d+)\s+kB", text, re.MULTILINE)
    return int(match.group(1)) * 1024 if match else None


@dataclass
class Package:
    name: str
    arch: str
    version: str
    upgradable_to: str | None = None
    upgrade_origin: str | None = None


def dpkg_packages(text: str) -> dict[tuple[str, str], Package]:
    """Ausgabe von ``dpkg-query -W`` (Paket, Version, Architektur, Status je Zeile)."""
    packages: dict[tuple[str, str], Package] = {}
    for line in text.splitlines():
        parts = line.split("\t")
        if len(parts) < 4 or not parts[3].startswith("ii"):
            continue
        name, version, arch = parts[0].strip(), parts[1].strip(), parts[2].strip()
        if not _PACKAGE_RE.match(name) or not version or len(version) > 128 or len(arch) > 32:
            continue
        packages[(name, arch)] = Package(name=name, arch=arch, version=version)
    return packages


_APT_RE = re.compile(
    r"^(?P<name>[a-z0-9][a-z0-9+.-]*)/(?P<origin>\S+)\s+(?P<version>\S+)\s+(?P<arch>\S+)"
    r"\s+\[upgradable from: (?P<old>[^\]]+)\]"
)


def apt_upgradable(text: str) -> list[tuple[str, str, str, str]]:
    """``apt list --upgradable``: (Name, Architektur, neue Version, Herkunft)."""
    result = []
    for line in text.splitlines():
        match = _APT_RE.match(line.strip())
        if match:
            result.append(
                (
                    match["name"][:128],
                    match["arch"][:32],
                    match["version"][:128],
                    match["origin"][:128],
                )
            )
    return result


def merge_upgrades(
    packages: dict[tuple[str, str], Package], upgrades: list[tuple[str, str, str, str]]
) -> None:
    for name, arch, version, origin in upgrades:
        for key in ((name, arch), (name, "all")):
            if key in packages:
                packages[key].upgradable_to = version
                packages[key].upgrade_origin = origin
                break


def is_security_origin(origin: str | None) -> bool:
    return bool(origin) and "security" in str(origin)


def services(units_text: str, files_text: str) -> list[dict[str, str]]:
    """Dienste aus ``systemctl list-units`` und ``systemctl list-unit-files``."""
    enabled: dict[str, str] = {}
    for line in files_text.splitlines():
        parts = line.split()
        if len(parts) >= 2 and _UNIT_RE.match(parts[0]):
            enabled[parts[0]] = parts[1][:20]
    result = []
    for line in units_text.splitlines():
        parts = line.split(None, 4)
        if len(parts) < 4 or not _UNIT_RE.match(parts[0]):
            continue
        unit, load, active, sub = parts[:4]
        if load != "loaded":
            continue
        result.append(
            {
                "name": unit[:200],
                "active": active[:20],
                "sub": sub[:20],
                "enabled": enabled.get(unit, "-"),
                "description": _clip(parts[4] if len(parts) > 4 else "", 200),
            }
        )
    return sorted(result, key=lambda s: s["name"])[:1000]


def usable_address(value: str) -> str | None:
    try:
        iface = ipaddress.ip_interface(value)
    except ValueError:
        return None
    ip = iface.ip
    if ip.is_loopback or ip.is_link_local or ip.is_multicast or ip.is_unspecified:
        return None
    return str(iface)


def ip_interfaces(text: str) -> list[dict[str, Any]]:
    """``ip -j addr show``: Schnittstellen ohne Loopback und Container-Bridges."""
    try:
        data = json.loads(text or "[]")
    except ValueError:
        return []
    result = []
    for entry in data if isinstance(data, list) else []:
        if not isinstance(entry, dict):
            continue
        name = str(entry.get("ifname") or "")
        if not re.fullmatch(r"[A-Za-z0-9._@-]{1,64}", name) or _IFACE_SKIP.match(name):
            continue
        name = name.split("@", 1)[0]
        mac = str(entry.get("address") or "").lower()
        if not re.fullmatch(r"([0-9a-f]{2}:){5}[0-9a-f]{2}", mac) or mac == "00:00:00:00:00:00":
            mac = ""
        addresses = []
        for info in entry.get("addr_info") or []:
            if not isinstance(info, dict) or info.get("scope") not in ("global", None):
                continue
            address = usable_address(f"{info.get('local')}/{info.get('prefixlen')}")
            if address and address not in addresses:
                addresses.append(address)
        if not addresses and not mac:
            continue  # rein virtuelle Schnittstelle ohne Bedeutung für die Doku
        mtu = entry.get("mtu")
        result.append(
            {
                "name": name,
                "mac": mac or None,
                "mtu": mtu if isinstance(mtu, int) and 68 <= mtu <= 65535 else None,
                "addresses": addresses,
            }
        )
    return result


def default_gateway(text: str) -> str | None:
    """``ip -j route show default``."""
    try:
        data = json.loads(text or "[]")
    except ValueError:
        return None
    for entry in data if isinstance(data, list) else []:
        if isinstance(entry, dict) and entry.get("gateway"):
            try:
                return str(ipaddress.ip_address(str(entry["gateway"])))
            except ValueError:
                continue
    return None


def resolv_nameservers(text: str) -> list[str]:
    result = []
    for line in text.splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[0] == "nameserver":
            try:
                result.append(str(ipaddress.ip_address(parts[1].split("%", 1)[0])))
            except ValueError:
                continue
    return list(dict.fromkeys(result))[:6]


_SS_PROC = re.compile(r'\("([^"]{1,64})",pid=(\d+)')


def listening_ports(text: str) -> list[dict[str, Any]]:
    """``ss -H -tuln`` bzw. ``ss -H -tulpn`` (mit Prozess, nur über den Helper)."""
    seen = set()
    result = []
    for line in text.splitlines():
        parts = line.split()
        if len(parts) < 5:
            continue
        proto = parts[0]
        if proto not in ("tcp", "udp"):
            continue
        state = parts[1]
        if proto == "tcp" and state != "LISTEN":
            continue
        local = parts[4]
        address, _, port_text = local.rpartition(":")
        if not port_text.isdigit():
            continue
        address = address.strip("[]").split("%", 1)[0] or "*"
        process = None
        match = _SS_PROC.search(line)
        if match:
            process = match.group(1)
        key = (proto, address, int(port_text))
        if key in seen:
            continue
        seen.add(key)
        result.append(
            {"proto": proto, "address": address[:64], "port": int(port_text), "process": process}
        )
    return sorted(result, key=lambda p: (p["port"], p["proto"], p["address"]))[:500]


@dataclass
class HelperOutput:
    ok: bool
    ports: list[dict[str, Any]] = field(default_factory=list)
    docker_available: bool = False
    docker_error: bool = False
    containers: list[dict[str, Any]] = field(default_factory=list)


def _labels(value: str) -> dict[str, str]:
    result = {}
    for part in value.split(","):
        key, sep, val = part.partition("=")
        if sep:
            result[key.strip()] = val.strip()
    return result


def helper_output(text: str) -> HelperOutput:
    lines = text.splitlines()
    if (
        not lines
        or lines[0].strip() != "#nexora-helper 1"
        or "#end" not in (line.strip() for line in lines)
    ):
        return HelperOutput(ok=False)
    sections: dict[str, list[str]] = {}
    current = None
    for line in lines[1:]:
        if line.startswith("#section "):
            current = line[9:].strip()
            sections[current] = []
        elif line.strip() == "#end":
            break
        elif current is not None:
            sections[current].append(line)
    out = HelperOutput(ok=True, ports=listening_ports("\n".join(sections.get("ports", []))))
    docker_lines = sections.get("docker", [])
    if docker_lines and docker_lines[0].strip() == "#absent":
        return out
    out.docker_available = True
    for line in docker_lines:
        if line.strip() == "#error docker":
            out.docker_error = True
            continue
        try:
            item = json.loads(line)
        except ValueError:
            continue
        if not isinstance(item, dict):
            continue
        labels = _labels(str(item.get("Labels") or ""))
        out.containers.append(
            {
                "name": _clip(item.get("Names"), 200),
                "image": _clip(item.get("Image"), 300),
                "state": _clip(item.get("State"), 30),
                "status": _clip(item.get("Status"), 100),
                "ports": _clip(item.get("Ports"), 500),
                "compose_project": _clip(labels.get("com.docker.compose.project"), 100) or None,
                "compose_service": _clip(labels.get("com.docker.compose.service"), 100) or None,
            }
        )
    out.containers = sorted(out.containers, key=lambda c: c["name"])[:500]
    return out
