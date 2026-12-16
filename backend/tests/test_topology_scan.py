"""Phase 7: Netzwerkscan und Topologie."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from nexora.api.app import create_app
from nexora.core.config import DiscoverySettings, ScanSettings, Settings
from nexora.db.models import Asset, Job, JobStatus, Role
from nexora.jobs.worker import Worker
from nexora.scan.scanner import ScanError, read_arp, scan, validate_network, validate_ports
from nexora.services import snmp as snmp_service
from nexora.snmp.collector import SnmpCollector
from tests.authhelpers import csrf, logged_in, make_user, reset_users
from tests.fakesnmp import FakeWalker, switch_data

API = "/api/v1"


# ------------------------------------------------------------------ Scanner


def test_validate_network() -> None:
    assert str(validate_network("192.168.10.7/24")) == "192.168.10.0/24"
    for bad in (
        "8.8.8.0/24",
        "10.0.0.0/8",
        "fe80::/64",
        "kaputt",
        "169.254.0.0/24",
        "127.0.0.0/29",
    ):
        with pytest.raises(ScanError):
            validate_network(bad)
    assert str(validate_network("127.0.0.0/29", allow_loopback=True)) == "127.0.0.0/29"
    assert validate_ports(None)[0] == 21
    with pytest.raises(ScanError):
        validate_ports([0])
    with pytest.raises(ScanError):
        validate_ports(list(range(1, 200)))


def test_read_arp(tmp_path: Path) -> None:
    arp = tmp_path / "arp"
    arp.write_text(
        "IP address  HW type  Flags  HW address  Mask  Device\n"
        "192.168.10.20  0x1  0x2  bc:24:11:00:01:05  *  eth0\n"
        "192.168.10.21  0x1  0x0  00:00:00:00:00:00  *  eth0\n"
    )
    assert read_arp(arp) == {"192.168.10.20": "bc:24:11:00:01:05"}
    assert read_arp(tmp_path / "fehlt") == {}


async def test_scan_loopback() -> None:
    server = await asyncio.start_server(lambda r, w: w.close(), "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    closed_port = port + 1 if port < 65535 else port - 1
    try:
        network = validate_network("127.0.0.0/29", allow_loopback=True)
        progress: list[tuple[int, int]] = []

        async def report(done: int, total: int) -> None:
            progress.append((done, total))

        results = await scan(network, [port, closed_port], port_timeout=0.5, progress=report)
    finally:
        server.close()
        await server.wait_closed()
    by_address = {r.address: r for r in results}
    # Auf Loopback lehnen alle Adressen aktiv ab (RST) und gelten damit als erreichbar
    assert len(results) == 6
    assert by_address["127.0.0.1"].open_ports == [port]
    assert by_address["127.0.0.2"].open_ports == []
    assert progress[-1] == (6, 6)


# ------------------------------------------------------------------ API


@pytest.fixture
def topo_settings(migrated_settings: Settings) -> Settings:
    return migrated_settings.model_copy(
        update={
            "discovery": DiscoverySettings(allow_loopback=True),
            "scan": ScanSettings(port_timeout_seconds=0.3, concurrency=64),
        }
    )


@pytest.fixture
async def app(topo_settings: Settings) -> AsyncIterator[FastAPI]:
    application = create_app(topo_settings)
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


async def _post(client: AsyncClient, path: str, body: Any = None) -> Any:
    return await client.post(API + path, json=body, headers=csrf(client))


async def test_scan_job(
    admin: AsyncClient, reader: AsyncClient, app: FastAPI, topo_settings: Settings
) -> None:
    server = await asyncio.start_server(lambda r, w: w.close(), "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    # Bekanntes Asset mit der Adresse 127.0.0.3
    known = (await _post(admin, "/assets", {"name": "bekannt", "asset_type": "server"})).json()
    iface = (
        await _post(admin, f"/assets/{known['asset']['id']}/interfaces", {"name": "eth0"})
    ).json()
    await _post(
        admin,
        f"/interfaces/{iface['id']}/addresses",
        {"address": "127.0.0.3/8", "is_primary": True},
    )
    try:
        assert (await _post(reader, "/scan", {"cidr": "127.0.0.0/29"})).status_code == 403
        assert (await _post(admin, "/scan", {"cidr": "8.8.8.0/24"})).status_code == 422
        response = await _post(admin, "/scan", {"cidr": "127.0.0.0/29", "ports": [port]})
        assert response.status_code == 202, response.text
        assert (await _post(admin, "/scan", {"cidr": "127.0.0.0/29"})).status_code == 409
        worker = Worker(topo_settings, engine=app.state.engine, worker_id="scan-worker")
        assert await worker.run_once() is True
    finally:
        server.close()
        await server.wait_closed()
    async with app.state.session_factory() as db:
        job: Job | None = await db.get(Job, uuid.UUID(response.json()["job_id"]))
        assert job is not None and job.status == JobStatus.SUCCEEDED, job and job.error
        assert job.result is not None
        assert job.result["alive"] == 6 and job.result["known"] == 1 and job.progress == 100
    clients = (await reader.get(f"{API}/network-clients", params={"show": "all"})).json()
    by_address = {c["address"]: c for c in clients}
    assert by_address["127.0.0.1"]["open_ports"] == [port]
    assert by_address["127.0.0.1"]["seen_via"] == "scan" and by_address["127.0.0.1"]["mac"] is None
    assert by_address["127.0.0.3"]["asset_id"] == known["asset"]["id"]
    unknown = (await reader.get(f"{API}/network-clients")).json()
    assert len(unknown) == 5
    # Übernahme eines Scan-Treffers ohne MAC
    accepted = await _post(
        admin, "/network-clients/accept", {"ids": [by_address["127.0.0.1"]["id"]]}
    )
    assert accepted.json()[0]["ok"] is True, accepted.text


async def test_topology_graph_and_manual_edges(
    admin: AsyncClient, reader: AsyncClient, app: FastAPI
) -> None:
    node = (await _post(admin, "/assets", {"name": "pve1", "asset_type": "pve_node"})).json()
    node_id = node["asset"]["id"]
    await _post(
        admin, f"/assets/{node_id}/interfaces", {"name": "enp1s0", "mac": "bc:24:11:aa:00:01"}
    )
    guest = (
        await _post(admin, "/assets", {"name": "web01", "asset_type": "lxc", "parent_id": node_id})
    ).json()
    guest_id = guest["asset"]["id"]
    gi = (
        await _post(
            admin,
            f"/assets/{guest_id}/interfaces",
            {"name": "eth0", "mac": "bc:24:11:00:02:01", "bridge": "vmbr0", "vlan_ids": [10]},
        )
    ).json()
    net = (
        await _post(
            admin, "/networks", {"name": "Server", "cidr": "192.168.10.0/24", "vlan_id": 10}
        )
    ).json()
    await _post(
        admin,
        f"/interfaces/{gi['id']}/addresses",
        {"address": "192.168.10.40/24", "is_primary": True},
    )
    switch = (await _post(admin, "/assets", {"name": "sw-keller", "asset_type": "switch"})).json()
    switch_id = switch["asset"]["id"]
    nas = (await _post(admin, "/assets", {"name": "nas", "asset_type": "nas"})).json()

    async def log(message: str, level: str) -> None:
        return None

    result = await SnmpCollector(FakeWalker(switch_data()), log).collect()
    async with app.state.session_factory() as db:
        asset = await db.get(Asset, uuid.UUID(switch_id))
        assert asset is not None
        await snmp_service.apply_result(db, asset, result)
        await db.commit()

    # Manuelle Kante
    assert (
        await _post(
            reader,
            "/topology/edges",
            {"source_asset_id": switch_id, "target_asset_id": nas["asset"]["id"]},
        )
    ).status_code == 403
    edge = await _post(
        admin,
        "/topology/edges",
        {
            "source_asset_id": switch_id,
            "target_asset_id": nas["asset"]["id"],
            "label": "Port 8 (Kabel blau)",
        },
    )
    assert edge.status_code == 201, edge.text
    duplicate = await _post(
        admin,
        "/topology/edges",
        {"source_asset_id": nas["asset"]["id"], "target_asset_id": switch_id},
    )
    assert duplicate.status_code == 409
    assert (
        await _post(
            admin, "/topology/edges", {"source_asset_id": switch_id, "target_asset_id": switch_id}
        )
    ).status_code == 422

    graph = (await reader.get(f"{API}/topology")).json()
    nodes = {n["id"]: n for n in graph["nodes"]}
    assert nodes[f"net:{net['id']}"]["kind"] == "network"
    assert nodes[guest_id]["vlans"] == [10]
    edges = {(e["kind"], e["source"], e["target"]): e for e in graph["edges"]}
    host = edges[("host", node_id, guest_id)]
    assert host["label"] == "vmbr0 · VLAN 10"
    lldp = [e for e in graph["edges"] if e["kind"] == "lldp"]
    assert len(lldp) == 1 and "Gi1/0/1 ↔ enp1s0" in lldp[0]["label"]
    fdb = [e for e in graph["edges"] if e["kind"] == "fdb"]
    assert len(fdb) == 1 and guest_id in (fdb[0]["source"], fdb[0]["target"])
    assert any(
        e["kind"] == "network" and f"net:{net['id']}" in (e["source"], e["target"])
        for e in graph["edges"]
    )
    manual = [e for e in graph["edges"] if e["kind"] == "manual"]
    assert manual[0]["label"] == "Port 8 (Kabel blau)" and manual[0]["manual_id"]

    # Manuelle Kanten überstehen eine erneute Discovery
    async with app.state.session_factory() as db:
        asset = await db.get(Asset, uuid.UUID(switch_id))
        assert asset is not None
        await snmp_service.apply_result(db, asset, result)
        await db.commit()
    assert len((await reader.get(f"{API}/topology/edges")).json()) == 1
    response = await admin.delete(f"{API}/topology/edges/{edge.json()['id']}", headers=csrf(admin))
    assert response.status_code == 204
    assert (await reader.get(f"{API}/topology/edges")).json() == []
