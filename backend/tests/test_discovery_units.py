"""Discovery ohne Datenbank: Parser, Adressprüfung, HTTPS-Client gegen echten TLS-Server."""

from __future__ import annotations

from collections.abc import AsyncIterator

import pytest

from nexora.discovery import pbs, pve
from nexora.discovery.http import (
    AddressNotAllowed,
    ApiClient,
    ApiError,
    CertificateMismatch,
    DiscoveryError,
    PermissionMissing,
    check_address,
    normalize_fingerprint,
    parse_base_url,
    probe_certificate,
)
from nexora.discovery.model import ObservedInterface
from tests.fakeproxmox import FakeServer, pbs_auth, pbs_routes, pve_auth, pve_routes

# ------------------------------------------------------------------ Parser


@pytest.mark.parametrize(
    ("raw", "host", "port"),
    [
        ("https://pve.lan", "pve.lan", 8006),
        ("https://PVE.lan:8443/", "pve.lan", 8443),
        ("https://192.168.10.2", "192.168.10.2", 8006),
        ("https://[fd00::2]:8006", "fd00::2", 8006),
    ],
)
def test_parse_base_url_valid(raw: str, host: str, port: int) -> None:
    endpoint = parse_base_url(raw, 8006)
    assert (endpoint.host, endpoint.port) == (host, port)


@pytest.mark.parametrize(
    "raw",
    [
        "http://pve.lan",
        "https://user:pw@pve.lan",
        "https://pve.lan/api2/json",
        "https://pve.lan?x=1",
        "https://pve.lan:99999",
        "https://bad_host!.lan",
        "ftp://pve.lan",
        "https://",
    ],
)
def test_parse_base_url_invalid(raw: str) -> None:
    with pytest.raises(ValueError):
        parse_base_url(raw, 8006)


@pytest.mark.parametrize(
    "address",
    [
        "127.0.0.1",
        "::1",
        "169.254.169.254",
        "fe80::1",
        "224.0.0.1",
        "0.0.0.0",  # noqa: S104 - Testwert
        "::ffff:127.0.0.1",
        "240.0.0.1",
    ],
)
def test_check_address_denied(address: str) -> None:
    with pytest.raises(AddressNotAllowed):
        check_address(address, allow_loopback=False)


@pytest.mark.parametrize("address", ["192.168.10.2", "10.0.0.1", "fd00::2", "8.8.8.8"])
def test_check_address_allowed(address: str) -> None:
    check_address(address, allow_loopback=False)


def test_check_address_loopback_only_when_allowed() -> None:
    check_address("127.0.0.1", allow_loopback=True)
    with pytest.raises(AddressNotAllowed):
        check_address("169.254.1.1", allow_loopback=True)


def test_normalize_fingerprint() -> None:
    raw = "ab" * 32
    assert normalize_fingerprint(raw) == ":".join(["AB"] * 32)
    assert normalize_fingerprint(" " + ":".join(["ab"] * 32)) == ":".join(["AB"] * 32)
    for bad in ("ab" * 31, "zz" * 32, ""):
        with pytest.raises(ValueError):
            normalize_fingerprint(bad)


def test_parse_options_and_interfaces() -> None:
    assert pve.parse_options("virtio=AA:BB:CC:DD:EE:FF,bridge=vmbr0,tag=10") == {
        "virtio": "AA:BB:CC:DD:EE:FF",
        "bridge": "vmbr0",
        "tag": "10",
    }
    assert pve.parse_options(None) == {}
    vm = pve.qemu_interfaces(
        {
            "net1": "e1000=AA:BB:CC:DD:EE:02,bridge=vmbr1,trunks=20;30,mtu=9000",
            "net0": "virtio=AA:BB:CC:DD:EE:01,bridge=vmbr0,tag=10",
            "name": "x",
        }
    )
    assert [i.name for i in vm] == ["net0", "net1"]
    assert vm[0].mac == "aa:bb:cc:dd:ee:01" and vm[0].vlan_ids == [10]
    assert vm[1].vlan_ids == [20, 30] and vm[1].mtu == 9000
    ct = pve.lxc_interfaces(
        {"net0": "name=eth0,hwaddr=AA:BB:CC:DD:EE:05,ip=192.168.1.5/24,ip6=dhcp,bridge=vmbr0"}
    )
    assert ct[0].name == "eth0" and ct[0].addresses == ["192.168.1.5/24"]
    assert ct[0].description == "net0"
    # Ungültiger Schnittstellenname fällt auf netN zurück
    assert pve.lxc_interfaces({"net0": "name=$(boom),bridge=vmbr0"})[0].name == "net0"


def test_usable_address_filters() -> None:
    assert pve.usable_address("192.168.1.5/24") == "192.168.1.5/24"
    assert pve.usable_address("2001:db8::5/64") == "2001:db8::5/64"
    for value in ("127.0.0.1/8", "fe80::1/64", "dhcp", "manual", "kaputt", None, "224.0.0.5/4"):
        assert pve.usable_address(value) is None


def test_merge_live_addresses_by_mac_ignores_foreign_interfaces() -> None:
    interfaces = [ObservedInterface(name="net0", mac="bc:24:11:00:01:01")]
    pve.merge_live_addresses(
        interfaces,
        pve_routes()["/api2/json/nodes/pve1/qemu/101/agent/network-get-interfaces"]["result"],
        by="mac",
    )
    assert interfaces[0].addresses == ["192.168.10.50/24"]


def test_merge_live_addresses_by_name_fills_mac() -> None:
    interfaces = [ObservedInterface(name="eth0")]
    pve.merge_live_addresses(
        interfaces,
        [{"name": "eth0", "hwaddr": "BC:24:11:00:01:05", "inet": "10.0.0.5/24"}],
        by="name",
    )
    assert interfaces[0].mac == "bc:24:11:00:01:05"
    assert interfaces[0].addresses == ["10.0.0.5/24"]


def test_pbs_guest_key() -> None:
    assert pbs.guest_key("vm", "101") == "vm:101"
    assert pbs.guest_key("ct", "0105") == "lxc:105"
    assert pbs.guest_key("host", "pve1") is None
    assert pbs.guest_key("vm", "abc") is None


def test_authorization_headers() -> None:
    assert pve.authorization_header("a@pve!t", "s") == "PVEAPIToken=a@pve!t=s"
    assert pbs.authorization_header("a@pbs!t", "s") == "PBSAPIToken=a@pbs!t:s"


# ------------------------------------------------------------------ HTTPS-Client


@pytest.fixture
async def server() -> AsyncIterator[FakeServer]:
    fake = FakeServer(routes=pve_routes(), accepted={pve_auth()})
    await fake.start()
    yield fake
    await fake.stop()


def _client(
    server: FakeServer, *, fingerprint: str | None = "", auth: str | None = None, **kwargs: object
) -> ApiClient:
    options: dict[str, object] = {
        "default_port": 8006,
        "authorization": auth or pve_auth(),
        "fingerprint": server.fingerprint if fingerprint == "" else fingerprint,
        "timeout": 3.0,
        "max_response_bytes": 1024 * 1024,
        "allow_loopback": True,
    }
    options.update(kwargs)
    return ApiClient(server.url, **options)  # type: ignore[arg-type]


async def test_probe_reads_certificate_without_credentials(server: FakeServer) -> None:
    info = await probe_certificate(server.url, default_port=8006, limit=3, allow_loopback=True)
    assert info.fingerprint == server.fingerprint
    assert info.self_signed is True
    assert info.trusted_by_system is False and info.system_error
    assert "pve.test" in info.subject
    assert server.authenticated_requests() == []


async def test_probe_rejects_loopback_by_default(server: FakeServer) -> None:
    with pytest.raises(AddressNotAllowed):
        await probe_certificate(server.url, default_port=8006, limit=3, allow_loopback=False)


async def test_pinned_request_succeeds(server: FakeServer) -> None:
    data = await _client(server).get("/api2/json/version")
    assert data["version"] == "9.1.2"
    assert server.requests[-1].authorization == pve_auth()


async def test_chunked_response(server: FakeServer) -> None:
    server.chunked = True
    nodes = await _client(server).get("/api2/json/nodes")
    assert nodes == [{"node": "pve1", "status": "online"}]


async def test_wrong_fingerprint_sends_no_token(server: FakeServer) -> None:
    client = _client(server, fingerprint="AB" * 32)
    with pytest.raises(CertificateMismatch) as excinfo:
        await client.get("/api2/json/version")
    assert excinfo.value.actual == server.fingerprint
    assert server.requests == []


async def test_system_ca_mode_rejects_self_signed(server: FakeServer) -> None:
    with pytest.raises(DiscoveryError, match="nicht vertrauenswürdig"):
        await _client(server, fingerprint=None).get("/api2/json/version")
    assert server.requests == []


async def test_http_errors(server: FakeServer) -> None:
    server.errors["/api2/json/nodes"] = (403, {"data": None, "message": "Permission check failed"})
    server.errors["/api2/json/cluster/status"] = (500, {"data": None})
    client = _client(server)
    with pytest.raises(PermissionMissing, match="Permission check failed"):
        await client.get("/api2/json/nodes")
    with pytest.raises(ApiError) as excinfo:
        await client.get("/api2/json/cluster/status")
    assert excinfo.value.status == 500
    with pytest.raises(ApiError) as excinfo:
        await _client(server, auth="PVEAPIToken=falsch").get("/api2/json/version")
    assert excinfo.value.status == 401


async def test_response_size_limit(server: FakeServer) -> None:
    server.routes["/api2/json/nodes"] = ["x" * 2000] * 100
    with pytest.raises(DiscoveryError, match="zu groß"):
        await _client(server, max_response_bytes=65536).get("/api2/json/nodes")
    server.chunked = True
    with pytest.raises(DiscoveryError, match="zu groß"):
        await _client(server, max_response_bytes=65536).get("/api2/json/nodes")


async def test_timeout(server: FakeServer) -> None:
    server.delay = 2
    with pytest.raises(DiscoveryError, match="Zeitüberschreitung"):
        await _client(server, timeout=0.5).get("/api2/json/version")


async def test_query_parameters_are_encoded(server: FakeServer) -> None:
    server.routes["/api2/json/x?ns=a+b%2Fc"] = "ok"
    assert await _client(server).get("/api2/json/x", {"ns": "a b/c"}) == "ok"


async def test_invalid_path_rejected(server: FakeServer) -> None:
    with pytest.raises(ValueError):
        await _client(server).get("/etc/passwd")


async def test_unreachable_host() -> None:
    client = ApiClient(
        "https://127.0.0.1:1",
        default_port=8006,
        authorization="x",
        fingerprint=None,
        timeout=2,
        max_response_bytes=65536,
        allow_loopback=True,
    )
    with pytest.raises(DiscoveryError, match="Keine Verbindung"):
        await client.get("/api2/json/version")


# ------------------------------------------------------------------ Collector


async def test_pve_collector(server: FakeServer) -> None:
    messages: list[tuple[str, str]] = []

    async def log(message: str, level: str) -> None:
        messages.append((level, message))

    result = await pve.PveCollector(_client(server), log).collect()
    assert result.complete is True
    assert result.scope_prefix == "pve:pve1:"
    keys = [o.external_key for o in result.observations]
    assert keys == ["pve:pve1:node:pve1", "pve:pve1:vm:101", "pve:pve1:lxc:105", "pve:pve1:lxc:106"]
    node, vm, ct, stopped = result.observations
    assert node.facts["cpu.cores"] == 4
    vmbr0 = next(i for i in node.interfaces if i.name == "vmbr0")
    assert vmbr0.addresses == ["192.168.10.2/24"]
    assert next(i for i in node.interfaces if i.name == "enp1s0").bridge == "vmbr0"
    assert vm.parent_key == node.external_key
    assert vm.interfaces[0].addresses == ["192.168.10.50/24"]
    assert vm.facts["memory.bytes"] == 4096 * 1024 * 1024
    assert vm.facts["pve.tags"] == ["docker", "prod"]
    assert ct.hostname == "pbs" and ct.interfaces[0].addresses == ["192.168.10.20/24"]
    assert stopped.interfaces[0].addresses == []
    assert any("Vorlage" in m for _, m in messages)


async def test_pve_collector_partial_and_agent_denied(server: FakeServer) -> None:
    server.errors["/api2/json/nodes/pve1/lxc"] = (500, {"data": None})
    server.errors["/api2/json/nodes/pve1/qemu/101/agent/network-get-interfaces"] = (
        403,
        {"data": None, "message": "Permission check failed (VM.GuestAgent.Audit)"},
    )

    async def log(message: str, level: str) -> None:
        return None

    result = await pve.PveCollector(_client(server), log).collect()
    assert result.complete is False
    assert [o.asset_type for o in result.observations] == ["pve_node", "vm"]
    assert result.observations[1].interfaces[0].addresses == []
    assert any("Gast-Agent" in w for w in result.warnings)


async def test_pve_collector_cluster_scope(server: FakeServer) -> None:
    server.routes["/api2/json/cluster/status"] = [
        {"type": "cluster", "name": "Home Lab"},
        {"type": "node", "name": "pve1"},
    ]

    async def log(message: str, level: str) -> None:
        return None

    result = await pve.PveCollector(_client(server), log).collect()
    assert result.scope_prefix == "pve:home-lab:"


async def test_pbs_collector(server: FakeServer) -> None:
    server.routes = pbs_routes()
    server.accepted = {pbs_auth()}

    async def log(message: str, level: str) -> None:
        return None

    client = _client(server, auth=pbs_auth())
    result = await pbs.PbsCollector(client, log).collect()
    assert result.complete is True
    assert result.backups is not None
    vm = result.backups["vm:101"]
    assert vm.count == 2 and vm.verify == "ok" and vm.protected is True and vm.size_bytes == 120
    assert vm.last_at is not None and vm.last_at.startswith("2025-12-16")
    assert result.backups["lxc:105"].verify == "none"
    assert "host:pve1" not in result.backups
    obs = result.observations[0]
    assert obs.external_key == "pbs:127.0.0.1:host"
    assert obs.facts["pbs.datastores"][0]["used_bytes"] == 400
    assert "192.168.10.20" in obs.match_addresses


async def test_pbs_collector_partial(server: FakeServer) -> None:
    server.routes = pbs_routes()
    server.accepted = {pbs_auth()}
    server.errors["/api2/json/admin/datastore/main/snapshots"] = (403, {"data": None})

    async def log(message: str, level: str) -> None:
        return None

    result = await pbs.PbsCollector(_client(server, auth=pbs_auth()), log).collect()
    assert result.complete is False and result.backups == {}


async def test_many_small_chunks_are_fast(server: FakeServer) -> None:
    """Regression: viele kleine Chunks dürfen nicht quadratisch langsam werden."""
    import time

    server.routes["/api2/json/nodes"] = ["x" * 50] * 4000  # ca. 200 KiB in 7-Byte-Chunks
    server.chunked = True
    started = time.monotonic()
    data = await _client(server, max_response_bytes=1024 * 1024).get("/api2/json/nodes")
    assert len(data) == 4000
    assert time.monotonic() - started < 2.0
