"""Release 1.0.0: Zugriffsschutz der neuen Endpunkte, Last- und Grenzfalltests."""

from __future__ import annotations

import asyncio
import time
import uuid
from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete

from nexora.api.app import create_app
from nexora.core.config import ReportSettings, Settings
from nexora.db.models import (
    Asset,
    AssetType,
    Interface,
    InterfaceLink,
    IpAddress,
    Job,
    JobStatus,
    Network,
    Report,
    Role,
)
from nexora.jobs.worker import Worker
from tests.authhelpers import csrf, logged_in, make_user, reset_users

API = "/api/v1"
ID = uuid.uuid4()

PROTECTED_GET = [
    "/topology",
    "/topology/edges",
    "/warnings",
    "/services",
    "/access-refs",
    "/reports",
    f"/reports/{ID}/download",
    f"/assets/{ID}/doc",
]
ADMIN_WRITES = [
    ("POST", "/scan", {"cidr": "192.168.1.0/24"}),
    ("POST", "/topology/edges", {"source_asset_id": str(ID), "target_asset_id": str(uuid.uuid4())}),
    ("POST", "/services", {"asset_id": str(ID), "name": "x"}),
    ("POST", "/access-refs", {"name": "x"}),
    ("POST", "/reports", {"scope": "all"}),
    ("PUT", f"/assets/{ID}/doc", {"content": "x"}),
    ("DELETE", f"/reports/{ID}", None),
    ("DELETE", f"/services/{ID}", None),
    ("DELETE", f"/access-refs/{ID}", None),
    ("DELETE", f"/topology/edges/{ID}", None),
]


@pytest.fixture
def load_settings(migrated_settings: Settings, tmp_path: Path) -> Settings:
    return migrated_settings.model_copy(
        update={"reports": ReportSettings(directory=tmp_path / "reports")}
    )


@pytest.fixture
async def app(load_settings: Settings) -> AsyncIterator[FastAPI]:
    application = create_app(load_settings)
    async with application.router.lifespan_context(application):
        await reset_users(application)
        async with application.state.session_factory() as db:
            await db.execute(delete(Report))
            await db.execute(delete(Network))
            await db.commit()
        yield application


def _client(app: FastAPI) -> AsyncClient:
    return AsyncClient(
        transport=ASGITransport(app=app, raise_app_exceptions=False), base_url="https://testserver"
    )


async def test_new_endpoints_require_login(app: FastAPI) -> None:
    async with _client(app) as anonymous:
        for path in PROTECTED_GET:
            response = await anonymous.get(API + path)
            assert response.status_code == 401, path


async def test_writes_need_admin_and_csrf(app: FastAPI) -> None:
    await make_user(app, "leser", Role.READONLY)
    await make_user(app, "chef", Role.ADMIN)
    async with _client(app) as reader, _client(app) as admin:
        await logged_in(reader, "leser")
        await logged_in(admin, "chef")
        for method, path, body in ADMIN_WRITES:
            response = await reader.request(
                method, API + path, json=body, headers=csrf(reader) | {"If-Match": '"1"'}
            )
            assert response.status_code == 403, (method, path, response.text)
            # Admin ohne CSRF-Token
            response = await admin.request(
                method, API + path, json=body, headers={"If-Match": '"1"'}
            )
            assert response.status_code == 403, (method, path, response.text)
            assert response.json()["code"] == "csrf_failed", (method, path)


async def test_edge_cases(app: FastAPI) -> None:
    await make_user(app, "chef", Role.ADMIN)
    async with _client(app) as admin:
        await logged_in(admin, "chef")
        headers = csrf(admin)
        # Kaputte und zu lange Eingaben
        assert (
            await admin.post(f"{API}/scan", json={"cidr": "10.0.0.0/8"}, headers=headers)
        ).status_code == 422
        assert (
            await admin.post(
                f"{API}/scan", json={"cidr": "192.168.1.0/24", "ports": [80] * 101}, headers=headers
            )
        ).status_code == 422
        too_long = "x" * 200_001
        created = await admin.post(
            f"{API}/assets", json={"name": "a", "asset_type": "server"}, headers=headers
        )
        asset_id = created.json()["asset"]["id"]
        response = await admin.put(
            f"{API}/assets/{asset_id}/doc",
            json={"content": too_long},
            headers=headers | {"If-Match": '"0"'},
        )
        assert response.status_code == 422
        response = await admin.put(
            f"{API}/assets/{asset_id}/doc", json={"content": "x"}, headers=headers
        )
        assert response.status_code == 428  # If-Match fehlt
        response = await admin.get(f"{API}/reports/kein-uuid/download")
        assert response.status_code == 422
        # Unicode und Sonderzeichen im Asset-Namen landen unverändert im Graphen
        await admin.post(
            f"{API}/assets", json={"name": "Küche <b>&\"'", "asset_type": "iot"}, headers=headers
        )
        graph = (await admin.get(f"{API}/topology")).json()
        assert any(n["label"] == "Küche <b>&\"'" for n in graph["nodes"])


async def test_load(app: FastAPI, load_settings: Settings) -> None:
    """300 Assets mit Schnittstellen, Adressen und Verbindungen: Antwortzeiten und Bericht."""
    async with app.state.session_factory() as db:
        network = Network(name="LAN", cidr="10.20.0.0/22", vlan_id=20)
        db.add(network)
        await db.flush()
        switch = Asset(name="sw-core", asset_type=AssetType.SWITCH)
        host = Asset(name="pve-last", asset_type=AssetType.PVE_NODE)
        db.add_all([switch, host])
        await db.flush()
        switch_ifaces = []
        for port in range(48):
            iface = Interface(asset_id=switch.id, name=f"Gi1/0/{port + 1}")
            db.add(iface)
            switch_ifaces.append(iface)
        await db.flush()
        for i in range(300):
            asset = Asset(
                name=f"gast-{i:03d}", asset_type=AssetType.LXC, parent_id=host.id, tags=["last"]
            )
            db.add(asset)
            await db.flush()
            iface = Interface(
                asset_id=asset.id,
                name="eth0",
                mac=f"bc:24:11:00:{i // 256:02x}:{i % 256:02x}",
                bridge="vmbr0",
                vlan_ids=[20],
            )
            db.add(iface)
            await db.flush()
            db.add(
                IpAddress(
                    interface_id=iface.id,
                    address=f"10.20.{i // 250}.{i % 250 + 2}/22",
                    network_id=network.id,
                    is_primary=True,
                )
            )
            db.add(
                InterfaceLink(
                    interface_id=switch_ifaces[i % 48].id,
                    kind="fdb",
                    remote_key=str(iface.mac),
                    remote_mac=str(iface.mac),
                    remote_asset_id=asset.id,
                    remote_interface_id=iface.id,
                )
            )
        await db.commit()

    await make_user(app, "chef", Role.ADMIN)
    async with _client(app) as admin:
        await logged_in(admin, "chef")
        timings: dict[str, float] = {}
        for path in (
            "/assets?limit=200",
            "/topology",
            "/warnings",
            "/system/summary",
            f"/networks/{network.id}",
        ):
            start = time.perf_counter()
            response = await admin.get(API + path)
            timings[path] = time.perf_counter() - start
            assert response.status_code == 200, (path, response.text)
        graph = (await admin.get(f"{API}/topology")).json()
        assert len([n for n in graph["nodes"] if n["kind"] == "asset"]) >= 302
        assert len([e for e in graph["edges"] if e["kind"] == "fdb"]) == 300
        assert max(timings.values()) < 5, timings

        # 50 gleichzeitige Anfragen
        start = time.perf_counter()
        responses = await asyncio.gather(*(admin.get(f"{API}/system/summary") for _ in range(50)))
        assert all(r.status_code == 200 for r in responses)
        assert time.perf_counter() - start < 15

        started = await admin.post(f"{API}/reports", json={"scope": "all"}, headers=csrf(admin))
        job_id = uuid.UUID(started.json()["job_id"])
    start = time.perf_counter()
    worker = Worker(load_settings, engine=app.state.engine, worker_id="load-worker")
    assert await worker.run_once() is True
    duration = time.perf_counter() - start
    async with app.state.session_factory() as db:
        job = await db.get(Job, job_id)
        assert job is not None and job.status == JobStatus.SUCCEEDED, job and job.error
        assert job.result is not None and job.result["size_bytes"] > 10_000
    assert duration < 60, duration
    print(
        f"\nAntwortzeiten: { {k: round(v, 3) for k, v in timings.items()} }, "
        f"Bericht mit 302 Assets: {duration:.1f} s"
    )


def test_os_label() -> None:
    from nexora.services.assets import os_label

    assert (
        os_label(AssetType.LXC, {"system.os_name": "Debian GNU/Linux 13 (trixie)"}) == "Debian 13"
    )
    assert os_label(AssetType.VM, {"os.type": "win11"}) == "Windows"
    assert os_label(AssetType.VM, {"os.type": "l26"}) == "Linux"
    assert os_label(AssetType.LXC, {"os.type": "alpine"}) == "Alpine Linux"
    assert os_label(AssetType.PVE_NODE, {}) == "Proxmox VE"
    assert os_label(AssetType.FIREWALL, {"opnsense.version": "25.7"}) == "OPNsense"
    assert os_label(AssetType.SWITCH, {}) is None
    assert os_label(AssetType.ACCESS_POINT, {}) is None
    assert os_label(AssetType.PRINTER, {}) == "Drucker-Firmware"
    assert os_label(AssetType.SERVER, {}) == "Unbekannt"


async def test_summary_counts_operating_systems(app: FastAPI) -> None:
    from nexora.db.models import AssetFact, RecordSource

    await make_user(app, "leser", Role.READONLY)
    async with app.state.session_factory() as db:
        for name, facts in (
            ("a", {"system.os_name": "Debian GNU/Linux 13 (trixie)"}),
            ("b", {"system.os_name": "Debian GNU/Linux 13 (trixie)"}),
            ("c", {"os.type": "win10"}),
        ):
            asset = Asset(name=name, asset_type=AssetType.VM)
            db.add(asset)
            await db.flush()
            for key, value in facts.items():
                db.add(
                    AssetFact(
                        asset_id=asset.id, key=key, value=value, source=RecordSource.DISCOVERY
                    )
                )
        await db.commit()
    async with _client(app) as reader:
        await logged_in(reader, "leser")
        summary = (await reader.get(f"{API}/system/summary")).json()
    assert summary["os_counts"] == {"Debian 13": 2, "Windows": 1}
