"""Phase 6 Ende-zu-Ende: OPNsense (Netze, Clients), SNMP (Profile, Geräte, Verbindungen)."""

from __future__ import annotations

import shutil
import socket
import subprocess
import time
import uuid
from collections.abc import AsyncIterator, Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from nexora.api.app import create_app
from nexora.core.config import DiscoverySettings, Settings, SnmpSettings
from nexora.db.models import Asset, AuditEvent, Job, JobStatus, Role, Secret
from nexora.discovery.http import ApiClient, DiscoveryError
from nexora.discovery.opnsense import OpnsenseCollector, interface_addresses
from nexora.jobs.worker import Worker
from nexora.services import snmp as snmp_service
from nexora.snmp.collector import SnmpCollector
from tests.authhelpers import csrf, logged_in, make_user, reset_users
from tests.fakeproxmox import OPN_KEY, OPN_SECRET, FakeServer, opnsense_auth, opnsense_routes
from tests.fakesnmp import FakeWalker, switch_data

API = "/api/v1"


@pytest.fixture
def netdev_settings(migrated_settings: Settings) -> Settings:
    return migrated_settings.model_copy(
        update={
            "discovery": DiscoverySettings(allow_loopback=True, request_timeout_seconds=5),
            "snmp": SnmpSettings(timeout_seconds=2, retries=1),
        }
    )


@pytest.fixture
async def app(netdev_settings: Settings) -> AsyncIterator[FastAPI]:
    application = create_app(netdev_settings)
    async with application.router.lifespan_context(application):
        await reset_users(application)
        yield application


async def _client(app: FastAPI, name: str, role: Role) -> AsyncClient:
    await make_user(app, name, role)
    client = AsyncClient(
        transport=ASGITransport(app=app, raise_app_exceptions=False), base_url="https://testserver"
    )
    await logged_in(client, name)
    return client


@pytest.fixture
async def admin(app: FastAPI) -> AsyncIterator[AsyncClient]:
    client = await _client(app, "chef", Role.ADMIN)
    yield client
    await client.aclose()


@pytest.fixture
async def reader(app: FastAPI) -> AsyncIterator[AsyncClient]:
    client = await _client(app, "leser", Role.READONLY)
    yield client
    await client.aclose()


@pytest.fixture
def worker(netdev_settings: Settings, app: FastAPI) -> Worker:
    return Worker(netdev_settings, engine=app.state.engine, worker_id="netdev-worker")


@pytest.fixture
async def opn() -> AsyncIterator[FakeServer]:
    fake = FakeServer(routes=opnsense_routes(), accepted={opnsense_auth()}, wrap=False)
    await fake.start()
    yield fake
    await fake.stop()


async def _post(client: AsyncClient, path: str, body: Any = None) -> Any:
    return await client.post(API + path, json=body, headers=csrf(client))


async def _job(app: FastAPI, worker: Worker, job_id: str) -> Job:
    assert await worker.run_once() is True
    async with app.state.session_factory() as db:
        job: Job | None = await db.get(Job, uuid.UUID(job_id))
        assert job is not None
        return job


# ------------------------------------------------------------------ OPNsense


def test_interface_address_formats() -> None:
    assert interface_addresses({"ipv4": [{"ipaddr": "10.0.0.1", "subnetbits": 24}]}) == [
        "10.0.0.1/24"
    ]
    assert interface_addresses({"ipv4": {"ipaddr": "10.0.0.1/16"}}) == ["10.0.0.1/16"]
    assert interface_addresses({"ipv4": ["10.0.0.1/8"], "ipv6": [{"ipaddr": "fe80::1"}]}) == [
        "10.0.0.1/8"
    ]
    assert interface_addresses({"ipv4": [{"ipaddr": "kaputt"}]}) == []


async def test_opnsense_collector(opn: FakeServer) -> None:
    client = ApiClient(
        opn.url,
        default_port=443,
        authorization=opnsense_auth(),
        fingerprint=opn.fingerprint,
        timeout=5,
        max_response_bytes=1 << 20,
        allow_loopback=True,
        path_prefix="/api/",
    )

    async def log(message: str, level: str) -> None:
        return None

    result = await OpnsenseCollector(client, log).collect()
    assert result.complete
    firewall = result.observations[0]
    assert firewall.asset_type == "firewall" and firewall.facts["opnsense.version"] == "25.1.6"
    assert [i.name for i in firewall.interfaces] == ["vtnet1", "vlan0.20", "vtnet0"]
    assert firewall.interfaces[1].vlan_ids == [20]
    assert {(n.cidr, n.vlan_id, n.gateway) for n in result.networks or []} == {
        ("192.168.10.0/24", None, "192.168.10.1"),
        ("192.168.20.0/24", 20, "192.168.20.1"),
        ("100.64.1.0/30", None, "100.64.1.2"),
    }
    clients = {c.mac: c for c in result.clients or []}
    assert set(clients) == {"bc:24:11:00:02:01", "a4:83:e7:11:22:33", "dc:a6:32:aa:bb:cc"}
    assert clients["a4:83:e7:11:22:33"].hostname == "iphone-anna"
    assert clients["a4:83:e7:11:22:33"].vendor == "Apple, Inc."
    assert clients["dc:a6:32:aa:bb:cc"].seen_via == "dhcp-static"
    assert clients["bc:24:11:00:02:01"].seen_via == "arp"
    with pytest.raises(ValueError):
        await client.get("/api2/json/version")


async def test_opnsense_missing_rights_and_lease_fallback(opn: FakeServer) -> None:
    routes = opnsense_routes()
    leases = routes.pop("/api/dnsmasq/leases/search")
    routes["/api/kea/leases4/search"] = leases
    opn.routes = routes
    opn.errors["/api/diagnostics/interface/get_arp"] = (403, {"message": "Forbidden"})
    client = ApiClient(
        opn.url,
        default_port=443,
        authorization=opnsense_auth(),
        fingerprint=opn.fingerprint,
        timeout=5,
        max_response_bytes=1 << 20,
        allow_loopback=True,
        path_prefix="/api/",
    )
    logs: list[str] = []

    async def log(message: str, level: str) -> None:
        logs.append(message)

    result = await OpnsenseCollector(client, log).collect()
    assert result.complete  # fehlendes ARP-Recht ist nur ein Hinweis
    assert result.observations[0].facts["opnsense.dhcp"] == "Kea"
    assert len(result.clients or []) == 2
    assert any("ARP" in w for w in result.warnings)


async def test_opnsense_legacy_interfaces_without_overview_api(opn: FakeServer) -> None:
    """Vor OPNsense 24.1 gibt es interfaces_info nicht (404): Ersatz über die Diagnose-API."""
    routes = opnsense_routes()
    del routes["/api/interfaces/overview/interfaces_info"]
    routes["/api/diagnostics/interface/getInterfaceConfig"] = {
        "vtnet1": {
            "macaddr": "bc:24:11:fe:00:01",
            "mtu": "1500",
            "ipv4": [{"ipaddr": "192.168.10.1", "subnetbits": 24}],
            "ipv6": [{"ipaddr": "fe80::1", "subnetbits": 64}],
        },
        "vlan0.20": {
            "macaddr": "bc:24:11:fe:00:01",
            "vlan": {"tag": 20},
            "ipv4": [{"ipaddr": "192.168.20.1", "subnetbits": 24}],
        },
        "lo0": {"ipv4": [{"ipaddr": "127.0.0.1", "subnetbits": 8}]},
    }
    routes["/api/diagnostics/interface/getInterfaceNames"] = {"vtnet1": "LAN", "opt1": "vlan0.20"}
    opn.routes = routes
    client = ApiClient(
        opn.url,
        default_port=443,
        authorization=opnsense_auth(),
        fingerprint=opn.fingerprint,
        timeout=5,
        max_response_bytes=1 << 20,
        allow_loopback=True,
        path_prefix="/api/",
    )

    async def log(message: str, level: str) -> None:
        return None

    result = await OpnsenseCollector(client, log).collect()
    firewall = result.observations[0]
    assert [i.name for i in firewall.interfaces] == ["vtnet1", "vlan0.20"]
    assert [i.description for i in firewall.interfaces] == ["LAN", "opt1"]
    assert firewall.interfaces[1].vlan_ids == [20]
    assert {(n.cidr, n.vlan_id) for n in result.networks or []} == {
        ("192.168.10.0/24", None),
        ("192.168.20.0/24", 20),
    }


async def test_opnsense_no_interface_api_at_all(opn: FakeServer) -> None:
    routes = opnsense_routes()
    del routes["/api/interfaces/overview/interfaces_info"]
    opn.routes = routes
    client = ApiClient(
        opn.url,
        default_port=443,
        authorization=opnsense_auth(),
        fingerprint=opn.fingerprint,
        timeout=5,
        max_response_bytes=1 << 20,
        allow_loopback=True,
        path_prefix="/api/",
    )

    async def log(message: str, level: str) -> None:
        return None

    with pytest.raises(DiscoveryError, match="404"):
        await OpnsenseCollector(client, log).collect()


async def test_opnsense_flow_networks_and_clients(
    admin: AsyncClient, reader: AsyncClient, app: FastAPI, worker: Worker, opn: FakeServer
) -> None:
    # Bekanntes Asset mit der MAC von web01 und ein von Hand angelegtes Netz
    web = await _post(admin, "/assets", {"name": "web01", "asset_type": "lxc"})
    await _post(
        admin,
        f"/assets/{web.json()['asset']['id']}/interfaces",
        {"name": "eth0", "mac": "bc:24:11:00:02:01"},
    )
    await _post(admin, "/networks", {"name": "Mein WAN", "cidr": "100.64.1.0/30"})

    bad = await _post(
        admin,
        "/discovery/sources",
        {
            "name": "fw",
            "kind": "opnsense",
            "base_url": opn.url,
            "token_id": "kurz",
            "token_secret": OPN_SECRET,
            "tls_mode": "pinned",
            "tls_fingerprint": opn.fingerprint,
        },
    )
    assert bad.status_code == 422
    source = await _post(
        admin,
        "/discovery/sources",
        {
            "name": "fw",
            "kind": "opnsense",
            "base_url": opn.url,
            "token_id": OPN_KEY,
            "token_secret": OPN_SECRET,
            "tls_mode": "pinned",
            "tls_fingerprint": opn.fingerprint,
        },
    )
    assert source.status_code == 201, source.text
    assert source.json()["base_url"].endswith(f":{opn.port}")
    run = await _post(admin, f"/discovery/sources/{source.json()['id']}/run")
    job = await _job(app, worker, run.json()["job_id"])
    assert job.status == JobStatus.SUCCEEDED, job.error
    assert job.result is not None
    assert job.result["networks_created"] == 2 and job.result["clients_unknown"] == 2

    networks = {n["cidr"]: n for n in (await admin.get(f"{API}/networks")).json()}
    assert networks["192.168.20.0/24"]["vlan_id"] == 20
    assert networks["192.168.20.0/24"]["source"] == "discovery"
    assert networks["100.64.1.0/30"]["name"] == "Mein WAN"  # von Hand angelegt: unberührt

    # Von Hand geänderter Name eines Discovery-Netzes bleibt erhalten
    iot = networks["192.168.20.0/24"]
    response = await admin.patch(
        f"{API}/networks/{iot['id']}",
        json={"name": "Smart Home"},
        headers=csrf(admin) | {"If-Match": f'"{iot["version"]}"'},
    )
    assert response.status_code == 200 and response.json()["locked_fields"] == ["name"]
    run = await _post(admin, f"/discovery/sources/{source.json()['id']}/run")
    await _job(app, worker, run.json()["job_id"])
    networks = {n["cidr"]: n for n in (await admin.get(f"{API}/networks")).json()}
    assert networks["192.168.20.0/24"]["name"] == "Smart Home"

    # Die Firewall selbst ist ein Fund in der Freigabeliste
    candidates = (await admin.get(f"{API}/discovery/candidates")).json()
    assert [c["asset_type"] for c in candidates] == ["firewall"]

    unknown = (await reader.get(f"{API}/network-clients")).json()
    assert {c["hostname"] for c in unknown} == {"iphone-anna", "pi-kamera"}
    known = (await reader.get(f"{API}/network-clients", params={"show": "known"})).json()
    assert [c["mac"] for c in known] == ["bc:24:11:00:02:01"]
    search = (
        await reader.get(f"{API}/network-clients", params={"q": "apple", "show": "all"})
    ).json()
    assert [c["hostname"] for c in search] == ["iphone-anna"]
    assert (
        await _post(reader, "/network-clients/accept", {"ids": [unknown[0]["id"]]})
    ).status_code == 403

    by_name = {c["hostname"]: c for c in unknown}
    response = await _post(
        admin,
        "/network-clients/accept",
        {
            "ids": [by_name["pi-kamera"]["id"], str(uuid.uuid4())],
            "asset_type": "iot",
        },
    )
    results = response.json()
    assert results[0]["ok"] is True and results[1]["ok"] is False
    camera = (await admin.get(f"{API}/assets/{results[0]['asset_id']}")).json()
    assert camera["asset"]["name"] == "pi-kamera" and camera["asset"]["asset_type"] == "iot"
    assert camera["interfaces"][0]["mac"] == "dc:a6:32:aa:bb:cc"
    assert camera["network"]["primary_address"] == "192.168.20.56"
    assert camera["network"]["subnet_mask"] == "255.255.255.0"
    assert camera["network"]["subnet"] == "192.168.20.0/24"
    assert camera["network"]["gateway"] == "192.168.20.1"

    again = await _post(admin, "/network-clients/accept", {"ids": [by_name["pi-kamera"]["id"]]})
    assert again.json()[0]["ok"] is False
    await _post(admin, "/network-clients/ignore", {"ids": [by_name["iphone-anna"]["id"]]})
    assert (await admin.get(f"{API}/network-clients")).json() == []
    ignored = (await admin.get(f"{API}/network-clients", params={"show": "ignored"})).json()
    assert [c["hostname"] for c in ignored] == ["iphone-anna"]
    summary = (await admin.get(f"{API}/system/summary")).json()
    assert summary["unknown_clients"] == 0


# ------------------------------------------------------------------ SNMP


def _free_udp_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.bind(("127.0.0.1", 0))
        port: int = sock.getsockname()[1]
        return port


@pytest.fixture(scope="module")
def snmpd(tmp_path_factory: pytest.TempPathFactory) -> Iterator[int]:
    binary = shutil.which("snmpd") or (
        "/usr/sbin/snmpd" if Path("/usr/sbin/snmpd").exists() else None
    )
    if binary is None:
        pytest.skip("snmpd nicht installiert")
    directory = tmp_path_factory.mktemp("snmpd")
    port = _free_udp_port()
    (directory / "snmpd.conf").write_text(
        "createUser nexora SHA-256 authpass12345 AES privpass12345\nrouser nexora priv\n"
        "sysName lab-switch\n"
    )
    process = subprocess.Popen(
        [
            binary,
            "-f",
            "-C",
            "-c",
            str(directory / "snmpd.conf"),
            "-Lf",
            str(directory / "log"),
            f"udp:127.0.0.1:{port}",
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    for _ in range(50):
        if (directory / "log").exists() and "NET-SNMP version" in (directory / "log").read_text():
            break
        time.sleep(0.1)
    yield port
    process.terminate()
    process.wait(timeout=5)


V3_PROFILE = {
    "name": "Switches v3",
    "snmp_version": "3",
    "username": "nexora",
    "auth_protocol": "SHA-256",
    "auth_key": "authpass12345",
    "priv_protocol": "AES",
    "priv_key": "privpass12345",
}


async def test_snmp_profiles(admin: AsyncClient, reader: AsyncClient, app: FastAPI) -> None:
    created = await _post(admin, "/snmp/profiles", V3_PROFILE)
    assert created.status_code == 201, created.text
    profile = created.json()
    assert "auth_key" not in profile and "authpass12345" not in created.text
    for bad in (
        {"name": "a", "snmp_version": "2c"},
        {"name": "b", "snmp_version": "3", "username": "x"},
        {
            "name": "c",
            "snmp_version": "3",
            "username": "x",
            "auth_protocol": "SHA",
            "auth_key": "kurz",
        },
        {
            "name": "d",
            "snmp_version": "3",
            "username": "x y",
            "auth_protocol": "SHA",
            "auth_key": "lang-genug-1",
        },
    ):
        assert (await _post(admin, "/snmp/profiles", bad)).status_code == 422, bad
    assert (await _post(admin, "/snmp/profiles", V3_PROFILE)).status_code == 409
    assert (await _post(reader, "/snmp/profiles", V3_PROFILE)).status_code == 403
    assert len((await reader.get(f"{API}/snmp/profiles")).json()) == 1

    # Neuer Name ohne neue Schlüssel: Geheimnis bleibt
    response = await admin.patch(
        f"{API}/snmp/profiles/{profile['id']}",
        json={"name": "Core"},
        headers=csrf(admin) | {"If-Match": f'"{profile["version"]}"'},
    )
    assert response.status_code == 200 and response.json()["name"] == "Core"
    # Wechsel auf v2c nur mit Community
    response = await admin.patch(
        f"{API}/snmp/profiles/{profile['id']}",
        json={"snmp_version": "2c"},
        headers=csrf(admin) | {"If-Match": '"2"'},
    )
    assert response.status_code == 422
    response = await admin.patch(
        f"{API}/snmp/profiles/{profile['id']}",
        json={"snmp_version": "2c", "community": "public123"},
        headers=csrf(admin) | {"If-Match": '"2"'},
    )
    assert response.status_code == 200 and response.json()["username"] is None
    async with app.state.session_factory() as db:
        secrets = (
            (await db.execute(select(Secret).where(Secret.purpose == "snmp_profile")))
            .scalars()
            .all()
        )
        assert len(secrets) == 1  # alte Geheimnisse gelöscht
        details = (
            (
                await db.execute(
                    select(AuditEvent.details).where(AuditEvent.action.like("snmp.profile%"))
                )
            )
            .scalars()
            .all()
        )
        assert all("public123" not in str(d) and "authpass" not in str(d) for d in details)
    response = await admin.delete(f"{API}/snmp/profiles/{profile['id']}", headers=csrf(admin))
    assert response.status_code == 204
    v1 = await _post(
        admin, "/snmp/profiles", {"name": "Drucker", "snmp_version": "1", "community": "public"}
    )
    assert v1.status_code == 201 and v1.json()["snmp_version"] == "1"
    assert (
        await _post(admin, "/snmp/profiles", {"name": "x", "snmp_version": "1"})
    ).status_code == 422


async def test_add_device_with_real_snmpd(
    admin: AsyncClient, app: FastAPI, worker: Worker, snmpd: int
) -> None:
    profile = (await _post(admin, "/snmp/profiles", V3_PROFILE)).json()
    probe = await _post(
        admin, "/snmp/probe", {"address": "127.0.0.1", "port": snmpd, "profile_id": profile["id"]}
    )
    assert probe.status_code == 200, probe.text
    assert probe.json()["sys_name"] == "lab-switch"
    wrong = await _post(
        admin,
        "/snmp/probe",
        {"address": "127.0.0.1", "port": _free_udp_port(), "profile_id": profile["id"]},
    )
    assert wrong.status_code == 422 and "Keine Antwort" in wrong.text

    device = await _post(
        admin,
        "/snmp/devices",
        {
            "address": "127.0.0.1",
            "port": snmpd,
            "profile_id": profile["id"],
            "name": "lab-switch",
            "asset_type": "switch",
        },
    )
    assert device.status_code == 201, device.text
    asset_id = device.json()["id"]
    duplicate = await _post(
        admin,
        "/snmp/devices",
        {
            "address": "127.0.0.1",
            "port": snmpd,
            "profile_id": profile["id"],
            "name": "doppelt",
            "asset_type": "switch",
        },
    )
    assert duplicate.status_code == 409
    # Das Hinzufügen hat bereits eine Abfrage eingereiht
    assert await worker.run_once() is True
    target = (await admin.get(f"{API}/assets/{asset_id}/snmp")).json()
    assert target["last_status"] == "succeeded", target["last_message"]
    detail = (await admin.get(f"{API}/assets/{asset_id}")).json()
    facts = {f["key"]: f["value"] for f in detail["facts"]}
    assert facts["snmp.sys_name"] == "lab-switch"
    assert detail["asset"]["hostname"] == "lab-switch"
    assert len(detail["interfaces"]) >= 2  # mgmt + Ethernet aus SNMP
    assert (
        await admin.delete(f"{API}/snmp/profiles/{profile['id']}", headers=csrf(admin))
    ).status_code == 409


async def test_links_suggestions_and_bulk_enable(
    admin: AsyncClient, reader: AsyncClient, app: FastAPI
) -> None:
    profile = (
        await _post(
            admin, "/snmp/profiles", {"name": "v2", "snmp_version": "2c", "community": "public123"}
        )
    ).json()
    switch = (await _post(admin, "/assets", {"name": "sw-keller", "asset_type": "switch"})).json()
    pve = (await _post(admin, "/assets", {"name": "pve1", "asset_type": "pve_node"})).json()
    await _post(
        admin,
        f"/assets/{pve['asset']['id']}/interfaces",
        {"name": "enp1s0", "mac": "bc:24:11:aa:00:01"},
    )
    web = (await _post(admin, "/assets", {"name": "web01", "asset_type": "lxc"})).json()
    await _post(
        admin,
        f"/assets/{web['asset']['id']}/interfaces",
        {"name": "eth0", "mac": "bc:24:11:00:02:01"},
    )

    enabled = await _post(
        admin, "/snmp/targets/enable", {"asset_ids": [switch["asset"]["id"]], "enabled": True}
    )
    assert enabled.status_code == 422  # ohne Profil
    enabled = await _post(
        admin,
        "/snmp/targets/enable",
        {"asset_ids": [switch["asset"]["id"]], "enabled": True, "profile_id": profile["id"]},
    )
    assert enabled.json()[0]["enabled"] is True

    async def log(message: str, level: str) -> None:
        return None

    result = await SnmpCollector(FakeWalker(switch_data()), log).collect()
    async with app.state.session_factory() as db:
        asset = await db.get(Asset, uuid.UUID(switch["asset"]["id"]))
        assert asset is not None
        applied = await snmp_service.apply_result(db, asset, result)
        await db.commit()
    assert applied["links"] == 4 and applied["links_resolved"] == 2

    links = (await reader.get(f"{API}/assets/{switch['asset']['id']}/links")).json()
    by_port = {link["port"]: link for link in links}
    assert by_port["Gi1/0/1"]["peer_name"] == "pve1" and by_port["Gi1/0/1"]["kind"] == "lldp"
    assert by_port["Gi1/0/1"]["peer_port"] == "enp1s0"
    assert by_port["Gi1/0/3"]["peer_name"] == "web01" and by_port["Gi1/0/3"]["vlan_id"] == 10
    # Gegenrichtung: web01 sieht, an welchem Switch-Port es hängt
    web_links = (await reader.get(f"{API}/assets/{web['asset']['id']}/links")).json()
    assert web_links == [
        {
            "direction": "remote",
            "kind": "fdb",
            "port": None,
            "peer_asset_id": switch["asset"]["id"],
            "peer_name": "sw-keller",
            "peer_port": "Gi1/0/3",
            "vlan_id": 10,
            "last_seen_at": web_links[0]["last_seen_at"],
        }
    ]
    suggestions = (await reader.get(f"{API}/snmp/suggestions")).json()
    assert [(s["address"], s["name"]) for s in suggestions] == [("192.168.10.6", "ap-flur")]
    assert suggestions[0]["seen_at"][0]["port"] == "Gi1/0/2"

    # Zweiter Lauf ersetzt die Verbindungen statt sie zu verdoppeln
    async with app.state.session_factory() as db:
        asset = await db.get(Asset, uuid.UUID(switch["asset"]["id"]))
        assert asset is not None
        await snmp_service.apply_result(db, asset, result)
        await db.commit()
    assert len((await reader.get(f"{API}/assets/{switch['asset']['id']}/links")).json()) == 4

    assert (
        await _post(
            reader, "/snmp/targets/enable", {"asset_ids": [switch["asset"]["id"]], "enabled": False}
        )
    ).status_code == 403
    targets = (await reader.get(f"{API}/snmp/targets")).json()
    assert {t["asset"]["name"] for t in targets} >= {"sw-keller", "pve1"}
    assert "web01" not in {t["asset"]["name"] for t in targets}  # LXC: kein SNMP-Typ
    settings = await admin.patch(
        f"{API}/snmp/settings", json={"interval_minutes": 30}, headers=csrf(admin)
    )
    assert settings.json()["interval_minutes"] == 30


async def test_snmp_target_updates_and_job_errors(
    admin: AsyncClient, app: FastAPI, worker: Worker, snmpd: int
) -> None:
    good = (await _post(admin, "/snmp/profiles", V3_PROFILE)).json()
    wrong = (
        await _post(
            admin, "/snmp/profiles", V3_PROFILE | {"name": "falsch", "auth_key": "falschfalsch1"}
        )
    ).json()
    asset = (await _post(admin, "/assets", {"name": "sw2", "asset_type": "switch"})).json()
    asset_id = asset["asset"]["id"]
    await _post(
        admin,
        "/snmp/targets/enable",
        {"asset_ids": [asset_id], "enabled": True, "profile_id": wrong["id"]},
    )

    # Ohne Adresse: endgültiger Fehler
    run = await _post(admin, f"/snmp/targets/{asset_id}/run")
    job = await _job(app, worker, run.json()["job_id"])
    assert job.status == JobStatus.FAILED and "Adresse" in (job.error or "")

    target = (await admin.get(f"{API}/assets/{asset_id}/snmp")).json()
    response = await admin.patch(
        f"{API}/snmp/targets/{asset_id}",
        json={"address": "127.0.0.1", "port": snmpd, "read_fdb": False},
        headers=csrf(admin) | {"If-Match": f'"{target["version"]}"'},
    )
    assert response.status_code == 200, response.text
    assert (
        response.json()["effective_address"] == "127.0.0.1" and response.json()["read_fdb"] is False
    )
    bad = await admin.patch(
        f"{API}/snmp/targets/{asset_id}",
        json={"address": "kein-ip"},
        headers=csrf(admin) | {"If-Match": f'"{response.json()["version"]}"'},
    )
    assert bad.status_code == 422

    # Falscher v3-Schlüssel: endgültiger Fehler, kein neuer Versuch
    run = await _post(admin, f"/snmp/targets/{asset_id}/run")
    assert (await _post(admin, f"/snmp/targets/{asset_id}/run")).status_code == 409
    job = await _job(app, worker, run.json()["job_id"])
    assert job.status == JobStatus.FAILED and job.attempts == 1
    assert "abgelehnt" in (job.error or "")

    # Richtiges Profil: Erfolg
    target = (await admin.get(f"{API}/assets/{asset_id}/snmp")).json()
    await admin.patch(
        f"{API}/snmp/targets/{asset_id}",
        json={"profile_id": good["id"]},
        headers=csrf(admin) | {"If-Match": f'"{target["version"]}"'},
    )
    assert (await _post(admin, "/snmp/run-all")).json()["enqueued"] == 1
    assert await worker.run_once() is True
    target = (await admin.get(f"{API}/assets/{asset_id}/snmp")).json()
    assert target["last_status"] == "succeeded", target["last_message"]

    await _post(admin, "/snmp/targets/enable", {"asset_ids": [asset_id], "enabled": False})
    assert (await _post(admin, f"/snmp/targets/{asset_id}/run")).status_code == 422
