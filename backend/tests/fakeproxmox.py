"""Nachgebildete Proxmox-VE- und PBS-API über echtes TLS (selbstsigniertes Zertifikat).

Der Server antwortet aus einem veränderbaren Pfad→Antwort-Verzeichnis und
protokolliert jede Anfrage samt Authorization-Header. So lässt sich prüfen, dass
bei falschem Zertifikat kein Token übertragen wird.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import hashlib
import ipaddress
import json
import ssl
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

PVE_TOKEN_ID = "nexora@pve!discovery"
PVE_SECRET = "0b1c2d3e-4f50-6172-8394-a5b6c7d8e9f0"
PBS_TOKEN_ID = "nexora@pbs!discovery"
PBS_SECRET = "9f8e7d6c-5b4a-3928-1706-f5e4d3c2b1a0"


def make_certificate(directory: Path, name: str = "pve.test") -> tuple[Path, Path, str]:
    key = ec.generate_private_key(ec.SECP256R1())
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, name)])
    now = dt.datetime.now(dt.UTC)
    cert = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - dt.timedelta(days=1))
        .not_valid_after(now + dt.timedelta(days=30))
        .add_extension(
            x509.SubjectAlternativeName(
                [x509.DNSName(name), x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]
            ),
            critical=False,
        )
        .sign(key, hashes.SHA256())
    )
    cert_path = directory / f"{name}.crt"
    key_path = directory / f"{name}.key"
    cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    key_path.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    digest = hashlib.sha256(cert.public_bytes(serialization.Encoding.DER)).hexdigest().upper()
    fingerprint = ":".join(digest[i : i + 2] for i in range(0, 64, 2))
    return cert_path, key_path, fingerprint


@dataclass
class Request:
    target: str
    authorization: str | None
    method: str = "GET"
    body: bytes = b""


@dataclass
class FakeServer:
    routes: dict[str, Any] = field(default_factory=dict)
    # Pfad → (Status, Body) für Fehlerfälle
    errors: dict[str, tuple[int, Any]] = field(default_factory=dict)
    accepted: set[str] = field(default_factory=set)
    requests: list[Request] = field(default_factory=list)
    chunked: bool = False
    # False: Antwort ohne {"data": …}-Hülle (OPNsense)
    wrap: bool = True
    delay: float = 0.0
    fingerprint: str = ""
    port: int = 0
    # False: unverschlüsseltes HTTP (Home Assistant)
    tls: bool = True
    # "METHOD pfad" → Text-Antwort (z. B. POST /api/template)
    text_routes: dict[str, str] = field(default_factory=dict)
    _server: asyncio.AbstractServer | None = None
    _tmp: tempfile.TemporaryDirectory[str] | None = None

    @property
    def url(self) -> str:
        return f"{'https' if self.tls else 'http'}://127.0.0.1:{self.port}"

    async def start(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        cert, key, self.fingerprint = make_certificate(Path(self._tmp.name))
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(cert, key)
        self._server = await asyncio.start_server(
            self._handle, "127.0.0.1", 0, ssl=ctx if self.tls else None
        )
        self.port = self._server.sockets[0].getsockname()[1]

    async def stop(self) -> None:
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()
        if self._tmp is not None:
            self._tmp.cleanup()

    def authenticated_requests(self) -> list[Request]:
        return [r for r in self.requests if r.authorization]

    async def _handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            head = await reader.readuntil(b"\r\n\r\n")
        except (asyncio.IncompleteReadError, asyncio.LimitOverrunError, ConnectionError):
            writer.close()
            return
        lines = head.decode("latin-1").split("\r\n")
        method, target, _ = lines[0].split(" ", 2)
        headers = {}
        for line in lines[1:]:
            if ":" in line:
                name, value = line.split(":", 1)
                headers[name.strip().lower()] = value.strip()
        auth = headers.get("authorization")
        length = int(headers.get("content-length", "0") or 0)
        request_body = await reader.readexactly(length) if length else b""
        self.requests.append(
            Request(target=target, authorization=auth, method=method, body=request_body)
        )
        if self.delay:
            await asyncio.sleep(self.delay)
        path = target.split("?", 1)[0]
        status: int
        body: Any
        if auth not in self.accepted:
            status, body = 401, {"data": None, "message": "authentication failure"}
        elif target in self.errors or path in self.errors:
            status, body = self.errors.get(target) or self.errors[path]
        elif f"{method} {path}" in self.text_routes:
            text = self.text_routes[f"{method} {path}"].encode()
            writer.write(
                f"HTTP/1.1 200 OK\r\nContent-Length: {len(text)}\r\n"
                "Content-Type: text/plain\r\nConnection: close\r\n\r\n".encode()
                + text
            )
            await writer.drain()
            writer.close()
            return
        elif target in self.routes or path in self.routes:
            route_value = self.routes.get(target, self.routes.get(path))
            status, body = 200, ({"data": route_value} if self.wrap else route_value)
        else:
            status, body = 404, {"data": None, "message": "no such path"}
        payload = json.dumps(body).encode()
        reason = {200: "OK", 401: "Unauthorized", 403: "Forbidden"}.get(status, "Error")
        if self.chunked:
            chunks = [payload[i : i + 7] for i in range(0, len(payload), 7)]
            body_bytes = b"".join(b"%x\r\n%s\r\n" % (len(c), c) for c in chunks) + b"0\r\n\r\n"
            header = f"HTTP/1.1 {status} {reason}\r\nTransfer-Encoding: chunked\r\n"
        else:
            body_bytes = payload
            header = f"HTTP/1.1 {status} {reason}\r\nContent-Length: {len(payload)}\r\n"
        writer.write(
            (header + "Content-Type: application/json\r\nConnection: close\r\n\r\n").encode()
            + body_bytes
        )
        try:
            await writer.drain()
        finally:
            writer.close()


# ------------------------------------------------------------------ Testdaten


def pve_routes() -> dict[str, Any]:
    node = "/api2/json/nodes/pve1"
    return {
        "/api2/json/version": {"version": "9.1.2", "release": "9.1"},
        "/api2/json/cluster/status": [{"type": "node", "name": "pve1", "online": 1}],
        "/api2/json/nodes": [{"node": "pve1", "status": "online"}],
        f"{node}/status": {
            "pveversion": "pve-manager/9.1.2",
            "kversion": "Linux 6.17.2-1-pve",
            "cpuinfo": {"model": "Intel N100", "cpus": 4, "sockets": 1},
            "memory": {"total": 16_000_000_000},
        },
        f"{node}/network": [
            {"iface": "lo", "type": "loopback"},
            {"iface": "enp1s0", "type": "eth", "active": 1},
            {
                "iface": "vmbr0",
                "type": "bridge",
                "cidr": "192.168.10.2/24",
                "gateway": "192.168.10.1",
                "bridge_ports": "enp1s0",
                "comments": "LAN",
            },
        ],
        f"{node}/dns": {"dns1": "192.168.10.1", "dns2": "9.9.9.9", "search": "lan"},
        f"{node}/qemu": [
            {"vmid": 101, "name": "docker-vm", "status": "running", "maxdisk": 34359738368},
            {"vmid": 9000, "name": "debian-template", "status": "stopped", "template": 1},
        ],
        f"{node}/qemu/101/config": {
            "name": "docker-vm",
            "net0": "virtio=BC:24:11:00:01:01,bridge=vmbr0,tag=10,firewall=1",
            "agent": "1",
            "cores": 2,
            "sockets": 1,
            "memory": "4096",
            "ostype": "l26",
            "onboot": 1,
            "tags": "docker;prod",
        },
        f"{node}/qemu/101/agent/network-get-interfaces": {
            "result": [
                {
                    "name": "lo",
                    "hardware-address": "00:00:00:00:00:00",
                    "ip-addresses": [{"ip-address": "127.0.0.1", "prefix": 8}],
                },
                {
                    "name": "eth0",
                    "hardware-address": "bc:24:11:00:01:01",
                    "ip-addresses": [
                        {"ip-address": "192.168.10.50", "ip-address-type": "ipv4", "prefix": 24},
                        {"ip-address": "fe80::be24:11ff:fe00:101", "prefix": 64},
                    ],
                },
                {
                    "name": "docker0",
                    "hardware-address": "02:42:ac:11:00:01",
                    "ip-addresses": [{"ip-address": "172.17.0.1", "prefix": 16}],
                },
            ]
        },
        f"{node}/lxc": [
            {"vmid": 105, "name": "pbs", "status": "running", "maxdisk": 8589934592},
            {"vmid": 106, "name": "dns", "status": "stopped", "maxdisk": 4294967296},
        ],
        f"{node}/lxc/105/config": {
            "hostname": "pbs",
            "net0": "name=eth0,bridge=vmbr0,hwaddr=BC:24:11:00:01:05,ip=192.168.10.20/24,"
            "gw=192.168.10.1,type=veth",
            "cores": 2,
            "memory": 2048,
            "ostype": "debian",
            "unprivileged": 1,
        },
        f"{node}/lxc/105/interfaces": [
            {"name": "lo", "hwaddr": "00:00:00:00:00:00", "inet": "127.0.0.1/8"},
            {"name": "eth0", "hwaddr": "bc:24:11:00:01:05", "inet": "192.168.10.20/24"},
        ],
        f"{node}/lxc/106/config": {
            "hostname": "dns",
            "net0": "name=eth0,bridge=vmbr0,hwaddr=BC:24:11:00:01:06,ip=dhcp,type=veth",
            "cores": 1,
            "memory": 512,
            "ostype": "alpine",
        },
    }


def pbs_routes() -> dict[str, Any]:
    store = "/api2/json/admin/datastore/main"
    return {
        "/api2/json/version": {"version": "4.0.18", "release": "4.0"},
        "/api2/json/admin/datastore": [{"store": "main"}],
        "/api2/json/status/datastore-usage": [
            {"store": "main", "total": 1000, "used": 400, "avail": 600}
        ],
        f"{store}/namespace": [{"ns": ""}],
        f"{store}/snapshots": [
            {
                "backup-type": "vm",
                "backup-id": "101",
                "backup-time": 1765800000,
                "size": 100,
                "verification": {"state": "failed"},
            },
            {
                "backup-type": "vm",
                "backup-id": "101",
                "backup-time": 1765886400,
                "size": 120,
                "verification": {"state": "ok"},
                "protected": True,
            },
            {"backup-type": "ct", "backup-id": "105", "backup-time": 1765880000, "size": 50},
            {"backup-type": "host", "backup-id": "pve1", "backup-time": 1765880000},
        ],
        "/api2/json/nodes/localhost/network": [
            {"name": "eth0", "cidr": "192.168.10.20/24"},
            {"name": "lo", "cidr": "127.0.0.1/8"},
        ],
    }


def pve_auth() -> str:
    return f"PVEAPIToken={PVE_TOKEN_ID}={PVE_SECRET}"


def pbs_auth() -> str:
    return f"PBSAPIToken={PBS_TOKEN_ID}:{PBS_SECRET}"


# ------------------------------------------------------------------ OPNsense

OPN_KEY = "w86XNZob/8Oq8aC5r0kbNarNtdpoQU781fyoeaOBQsBwkXUt"
OPN_SECRET = "XeD26XVrJ5ilAc/EmglCRC+0j2e57tRsjHwFepOseySWLM53pJASeTA3"


def opnsense_auth() -> str:
    import base64

    return "Basic " + base64.b64encode(f"{OPN_KEY}:{OPN_SECRET}".encode()).decode()


def opnsense_routes() -> dict[str, Any]:
    return {
        "/api/core/firmware/info": {"product_version": "25.1.6", "product_name": "OPNsense"},
        "/api/interfaces/overview/interfaces_info": {
            "total": 4,
            "rows": [
                {
                    "identifier": "lan",
                    "description": "LAN",
                    "device": "vtnet1",
                    "macaddr": "bc:24:11:fe:00:01",
                    "mtu": "1500",
                    "ipv4": [{"ipaddr": "192.168.10.1", "subnetbits": 24}],
                    "ipv6": [{"ipaddr": "fe80::1", "subnetbits": 64}],
                },
                {
                    "identifier": "opt1",
                    "description": "IoT",
                    "device": "vlan0.20",
                    "macaddr": "bc:24:11:fe:00:01",
                    "vlan_tag": "20",
                    "ipv4": [{"ipaddr": "192.168.20.1/24"}],
                },
                {
                    "identifier": "wan",
                    "description": "WAN",
                    "device": "vtnet0",
                    "macaddr": "bc:24:11:fe:00:00",
                    "ipv4": [{"ipaddr": "100.64.1.2", "subnetbits": 30}],
                },
                {
                    "identifier": "lo0",
                    "description": "Loopback",
                    "device": "lo0",
                    "ipv4": [{"ipaddr": "127.0.0.1", "subnetbits": 8}],
                },
            ],
        },
        "/api/diagnostics/interface/get_arp": [
            {
                "mac": "bc:24:11:00:02:01",
                "ip": "192.168.10.40",
                "intf": "vtnet1",
                "intf_description": "LAN",
                "manufacturer": "Proxmox",
                "hostname": "web01.lan",
                "expired": False,
            },
            {
                "mac": "a4:83:e7:11:22:33",
                "ip": "192.168.20.55",
                "intf": "vlan0.20",
                "intf_description": "IoT",
                "manufacturer": "Apple, Inc.",
                "hostname": "",
                "expired": False,
            },
            {"mac": "ff:ff:ff:ff:ff:ff", "ip": "192.168.10.255", "intf": "vtnet1"},
        ],
        "/api/dnsmasq/leases/search": {
            "rows": [
                {
                    "address": "192.168.20.56",
                    "hwaddr": "dc:a6:32:aa:bb:cc",
                    "hostname": "pi-kamera",
                    "if_descr": "IoT",
                    "is_reserved": "1",
                },
                {
                    "address": "192.168.20.55",
                    "hwaddr": "a4:83:e7:11:22:33",
                    "hostname": "iphone-anna",
                    "if_descr": "IoT",
                },
            ],
            "total": 2,
        },
    }


# ------------------------------------------------------------------ Home Assistant

HA_TOKEN = "eyJhbGciOiJIUzI1NiJ9.eyJpc3MiOiJuZXhvcmEifQ.c2lnbmF0dXJlLXRlc3Q"


def ha_routes() -> dict[str, Any]:
    return {
        "/api/config": {
            "version": "2026.12.1",
            "location_name": "Zuhause",
            "time_zone": "Europe/Berlin",
            "components": ["mqtt", "sensor", "sensor.mqtt", "zha", "hue", "light.hue"],
        },
        "/api/states": [
            {
                "entity_id": "light.kueche",
                "state": "on",
                "attributes": {"friendly_name": "Küche Licht"},
            },
            {
                "entity_id": "sensor.temp_bad",
                "state": "21.5",
                "attributes": {"friendly_name": "Bad Temperatur"},
            },
            {"entity_id": "sensor.keller", "state": "unavailable", "attributes": {}},
            {"entity_id": "<script>", "state": "x", "attributes": {}},
        ],
    }


def ha_template() -> str:
    return json.dumps(
        {
            "areas": ["Küche", "Bad"],
            "devices": [
                {
                    "id": "d1",
                    "name": "Hue Bridge",
                    "manufacturer": "Signify",
                    "model": "BSB002",
                    "area": "Küche",
                    "entities": 3,
                },
                {
                    "id": "d2",
                    "name": "Thermometer",
                    "manufacturer": "Aqara",
                    "model": None,
                    "area": "Bad",
                    "entities": 2,
                },
            ],
        }
    )
