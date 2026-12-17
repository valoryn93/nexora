"""Discovery Ende-zu-Ende: API, Job im Worker, Abgleich mit dem Bestand (echtes PostgreSQL)."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from nexora.api.app import create_app
from nexora.core.config import DiscoverySettings, Settings
from nexora.db.models import (
    AssetFact,
    AuditEvent,
    ChangeEvent,
    Job,
    JobSchedule,
    JobStatus,
    RecordSource,
    Role,
)
from nexora.jobs.worker import Worker
from tests.authhelpers import csrf, logged_in, make_user, reset_users
from tests.fakeproxmox import (
    PBS_SECRET,
    PBS_TOKEN_ID,
    PVE_SECRET,
    PVE_TOKEN_ID,
    FakeServer,
    pbs_auth,
    pbs_routes,
    pve_auth,
    pve_routes,
)

API = "/api/v1"


@pytest.fixture
def disc_settings(migrated_settings: Settings) -> Settings:
    return migrated_settings.model_copy(
        update={"discovery": DiscoverySettings(allow_loopback=True, request_timeout_seconds=5)}
    )


@pytest.fixture
async def app(disc_settings: Settings) -> AsyncIterator[FastAPI]:
    application = create_app(disc_settings)
    async with application.router.lifespan_context(application):
        await reset_users(application)
        yield application


@pytest.fixture
async def admin(app: FastAPI) -> AsyncIterator[AsyncClient]:
    await make_user(app, "chef", Role.ADMIN)
    transport = ASGITransport(app=app, raise_app_exceptions=False)
    async with AsyncClient(transport=transport, base_url="https://testserver") as client:
        await logged_in(client, "chef")
        yield client


@pytest.fixture
async def reader(app: FastAPI) -> AsyncIterator[AsyncClient]:
    await make_user(app, "leser", Role.READONLY)
    transport = ASGITransport(app=app, raise_app_exceptions=False)
    async with AsyncClient(transport=transport, base_url="https://testserver") as client:
        await logged_in(client, "leser")
        yield client


@pytest.fixture
async def pve_server() -> AsyncIterator[FakeServer]:
    fake = FakeServer(routes=pve_routes(), accepted={pve_auth()})
    await fake.start()
    yield fake
    await fake.stop()


@pytest.fixture
async def pbs_server() -> AsyncIterator[FakeServer]:
    fake = FakeServer(routes=pbs_routes(), accepted={pbs_auth()})
    await fake.start()
    yield fake
    await fake.stop()


@pytest.fixture
def worker(disc_settings: Settings, app: FastAPI) -> Worker:
    return Worker(disc_settings, engine=app.state.engine, worker_id="disc-worker")


async def _post(client: AsyncClient, path: str, body: Any = None) -> Any:
    return await client.post(API + path, json=body, headers=csrf(client))


async def _create_pve(admin: AsyncClient, server: FakeServer, **extra: Any) -> dict[str, Any]:
    body = {
        "name": "pve1",
        "kind": "pve",
        "base_url": server.url,
        "token_id": PVE_TOKEN_ID,
        "token_secret": PVE_SECRET,
        "tls_mode": "pinned",
        "tls_fingerprint": server.fingerprint.lower().replace(":", ""),
        "interval_minutes": 15,
    } | extra
    response = await _post(admin, "/discovery/sources", body)
    assert response.status_code == 201, response.text
    data: dict[str, Any] = response.json()
    return data


async def _run(admin: AsyncClient, worker: Worker, app: FastAPI, source_id: str) -> Job:
    response = await _post(admin, f"/discovery/sources/{source_id}/run")
    assert response.status_code == 202, response.text
    job_id = uuid.UUID(response.json()["job_id"])
    assert await worker.run_once() is True
    async with app.state.session_factory() as db:
        job: Job | None = await db.get(Job, job_id)
        assert job is not None
        return job


async def _candidates(client: AsyncClient, status: str = "pending") -> dict[str, dict[str, Any]]:
    response = await client.get(f"{API}/discovery/candidates", params={"status": status})
    assert response.status_code == 200
    return {c["external_key"]: c for c in response.json()}


async def _asset(client: AsyncClient, asset_id: str) -> dict[str, Any]:
    response = await client.get(f"{API}/assets/{asset_id}")
    assert response.status_code == 200
    data: dict[str, Any] = response.json()
    return data


def _facts(detail: dict[str, Any]) -> dict[str, Any]:
    return {f["key"]: f["value"] for f in detail["facts"]}


# ------------------------------------------------------------------ Tests


async def test_probe_and_source_lifecycle(
    admin: AsyncClient, app: FastAPI, pve_server: FakeServer
) -> None:
    response = await _post(admin, "/discovery/probe", {"kind": "pve", "base_url": pve_server.url})
    assert response.status_code == 200, response.text
    probe = response.json()
    assert probe["fingerprint"] == pve_server.fingerprint
    assert probe["self_signed"] is True and probe["trusted_by_system"] is False
    assert pve_server.authenticated_requests() == []

    source = await _create_pve(admin, pve_server)
    assert source["tls_fingerprint"] == pve_server.fingerprint
    assert "token_secret" not in source and PVE_SECRET not in str(source)

    async with app.state.session_factory() as db:
        schedule = await db.get(JobSchedule, f"discovery:{source['id']}")
        assert schedule is not None and schedule.enabled and schedule.interval_seconds == 900
        audit = (
            await db.execute(
                select(AuditEvent).where(AuditEvent.action == "discovery.source_created")
            )
        ).scalar_one()
        assert PVE_SECRET not in str(audit.details)

    # Intervall 0 = nur manuell: Zeitplan deaktiviert
    response = await admin.patch(
        f"{API}/discovery/sources/{source['id']}",
        json={"interval_minutes": 0},
        headers=csrf(admin) | {"If-Match": f'"{source["version"]}"'},
    )
    assert response.status_code == 200, response.text
    assert response.json()["version"] == source["version"] + 1
    async with app.state.session_factory() as db:
        schedule = await db.get(JobSchedule, f"discovery:{source['id']}")
        assert schedule is not None and schedule.enabled is False

    # Veraltete Version
    response = await admin.patch(
        f"{API}/discovery/sources/{source['id']}",
        json={"name": "neu"},
        headers=csrf(admin) | {"If-Match": f'"{source["version"]}"'},
    )
    assert response.status_code == 412

    response = await admin.delete(f"{API}/discovery/sources/{source['id']}", headers=csrf(admin))
    assert response.status_code == 204
    async with app.state.session_factory() as db:
        assert await db.get(JobSchedule, f"discovery:{source['id']}") is None


@pytest.mark.parametrize(
    ("change", "fragment"),
    [
        ({"base_url": "http://192.168.10.2:8006"}, "https"),
        ({"base_url": "https://pve.lan/api2"}, "Pfad"),
        ({"token_id": "root"}, "Token-ID"),
        ({"token_secret": "kurz"}, "Token-Geheimnis"),
        ({"tls_fingerprint": None}, "Fingerabdruck"),
        ({"tls_fingerprint": "AB:CD"}, "Fingerabdruck"),
        ({"interval_minutes": 3}, "Intervall"),
    ],
)
async def test_source_validation(
    admin: AsyncClient, pve_server: FakeServer, change: dict[str, Any], fragment: str
) -> None:
    body = {
        "name": "x",
        "kind": "pve",
        "base_url": pve_server.url,
        "token_id": PVE_TOKEN_ID,
        "token_secret": PVE_SECRET,
        "tls_mode": "pinned",
        "tls_fingerprint": pve_server.fingerprint,
    } | change
    response = await _post(admin, "/discovery/sources", body)
    assert response.status_code == 422, response.text
    assert fragment in response.text


async def test_permissions(reader: AsyncClient, admin: AsyncClient, pve_server: FakeServer) -> None:
    source = await _create_pve(admin, pve_server)
    assert (await reader.get(f"{API}/discovery/sources")).status_code == 200
    assert (await reader.get(f"{API}/discovery/candidates")).status_code == 200
    for path, body in (
        ("/discovery/probe", {"kind": "pve", "base_url": pve_server.url}),
        ("/discovery/sources", {"name": "y"}),
        (f"/discovery/sources/{source['id']}/run", None),
        (f"/discovery/candidates/{uuid.uuid4()}/accept", None),
        (f"/discovery/candidates/{uuid.uuid4()}/ignore", None),
    ):
        response = await _post(reader, path, body)
        assert response.status_code == 403, (path, response.text)
    response = await reader.delete(f"{API}/discovery/sources/{source['id']}", headers=csrf(reader))
    assert response.status_code == 403


async def test_full_discovery_flow(
    admin: AsyncClient,
    app: FastAPI,
    worker: Worker,
    pve_server: FakeServer,
    pbs_server: FakeServer,
) -> None:
    # Ein von Hand angelegtes Asset mit der MAC des PBS-Containers
    response = await _post(admin, "/assets", {"name": "PBS-Container", "asset_type": "lxc"})
    assert response.status_code == 201, response.text
    manual_id = response.json()["asset"]["id"]
    response = await _post(
        admin, f"/assets/{manual_id}/interfaces", {"name": "eth0", "mac": "bc:24:11:00:01:05"}
    )
    assert response.status_code == 201, response.text

    source = await _create_pve(admin, pve_server)
    job = await _run(admin, worker, app, source["id"])
    assert job.status == JobStatus.SUCCEEDED, job.error
    assert job.result is not None and job.result["candidates_pending"] == 4

    candidates = await _candidates(admin)
    assert set(candidates) == {
        "pve:pve1:node:pve1",
        "pve:pve1:vm:101",
        "pve:pve1:lxc:105",
        "pve:pve1:lxc:106",
    }
    ct = candidates["pve:pve1:lxc:105"]
    assert ct["suggested_asset"]["id"] == manual_id
    assert "MAC" in ct["suggestion_reason"]
    assert "192.168.10.20/24" in ct["addresses"]

    # Doppelter Start wird abgelehnt, solange ein Lauf wartet
    assert (await _post(admin, f"/discovery/sources/{source['id']}/run")).status_code == 202
    assert (await _post(admin, f"/discovery/sources/{source['id']}/run")).status_code == 409
    assert await worker.run_once() is True

    node = await _post(
        admin, f"/discovery/candidates/{candidates['pve:pve1:node:pve1']['id']}/accept"
    )
    assert node.status_code == 200, node.text
    node_id = node.json()["id"]
    vm = await _post(admin, f"/discovery/candidates/{candidates['pve:pve1:vm:101']['id']}/accept")
    vm_id = vm.json()["id"]
    linked = await _post(admin, f"/discovery/candidates/{ct['id']}/link", {"asset_id": manual_id})
    assert linked.status_code == 200, linked.text
    ignored = await _post(
        admin, f"/discovery/candidates/{candidates['pve:pve1:lxc:106']['id']}/ignore"
    )
    assert ignored.json()["status"] == "ignored"
    # Zweimal annehmen geht nicht
    again = await _post(
        admin, f"/discovery/candidates/{candidates['pve:pve1:vm:101']['id']}/accept"
    )
    assert again.status_code == 404

    # Ein von Hand gesetzter Wert bleibt erhalten
    response = await admin.put(
        f"{API}/assets/{vm_id}/facts/os.type", json={"value": "Debian 13"}, headers=csrf(admin)
    )
    assert response.status_code == 200, response.text

    job = await _run(admin, worker, app, source["id"])
    assert job.status == JobStatus.SUCCEEDED, job.error
    assert await _candidates(admin) == {}
    assert set(await _candidates(admin, "ignored")) == {"pve:pve1:lxc:106"}

    vm_detail = await _asset(admin, vm_id)
    assert vm_detail["asset"]["name"] == "docker-vm"
    assert vm_detail["parent"]["id"] == node_id
    assert vm_detail["asset"]["source"] == "discovery"
    net0 = vm_detail["interfaces"][0]
    assert net0["name"] == "net0" and net0["vlan_ids"] == [10] and net0["bridge"] == "vmbr0"
    assert [a["address"] for a in vm_detail["addresses"]] == ["192.168.10.50/24"]
    assert vm_detail["addresses"][0]["is_primary"] is True
    facts = _facts(vm_detail)
    assert facts["os.type"] == "Debian 13"
    assert facts["pve.status"] == "running" and facts["cpu.cores"] == 2
    # Ohne eigenes Gateway/DNS übernimmt der Gast die Werte des Proxmox-Hosts
    network = vm_detail["network"]
    assert network["primary_address"] == "192.168.10.50"
    assert network["subnet_mask"] == "255.255.255.0"
    assert (network["gateway"], network["gateway_source"]) == ("192.168.10.1", "host")
    assert (network["dns_servers"], network["dns_source"]) == (["192.168.10.1", "9.9.9.9"], "host")
    node_facts = _facts(await _asset(admin, node_id))
    assert node_facts["pve.gateway"] == "192.168.10.1"

    ct_detail = await _asset(admin, manual_id)
    assert ct_detail["asset"]["name"] == "PBS-Container"  # von Hand gesetzt: bleibt
    assert ct_detail["asset"]["hostname"] == "pbs"
    eth0 = [i for i in ct_detail["interfaces"] if i["name"] == "eth0"]
    assert len(eth0) == 1  # die manuelle Schnittstelle hat Vorrang
    assert ct_detail["addresses"] == []

    async with app.state.session_factory() as db:
        events = (
            (
                await db.execute(
                    select(ChangeEvent).where(
                        ChangeEvent.asset_id == uuid.UUID(vm_id),
                        ChangeEvent.source == RecordSource.DISCOVERY,
                    )
                )
            )
            .scalars()
            .all()
        )
        assert any(e.object_type == "interface" and e.action == "created" for e in events)
        manual_fact = (
            await db.execute(
                select(AssetFact).where(
                    AssetFact.asset_id == uuid.UUID(vm_id), AssetFact.key == "os.type"
                )
            )
        ).scalar_one()
        assert manual_fact.source == RecordSource.MANUAL

    # Dritter Lauf ohne Änderungen
    job = await _run(admin, worker, app, source["id"])
    assert job.result is not None and job.result["updated"] == 0

    # VM verschwindet -> "nicht mehr gesehen"; nichts wird gelöscht
    routes = pve_routes()
    routes["/api2/json/nodes/pve1/qemu"] = []
    pve_server.routes = routes
    job = await _run(admin, worker, app, source["id"])
    assert job.result is not None and job.result["missing"] == 1
    assert (await _asset(admin, vm_id))["asset"]["status"] == "missing"

    # Unvollständiger Lauf markiert nichts zusätzlich
    pve_server.errors["/api2/json/nodes/pve1/lxc"] = (500, {"data": None})
    job = await _run(admin, worker, app, source["id"])
    assert job.status == JobStatus.SUCCEEDED and job.result is not None
    assert job.result["status"] == "partial" and job.result["missing"] == 0
    assert (await _asset(admin, manual_id))["asset"]["status"] == "active"
    sources = (await admin.get(f"{API}/discovery/sources")).json()
    assert sources[0]["last_status"] == "partial"

    # VM taucht wieder auf
    pve_server.errors.clear()
    pve_server.routes = pve_routes()
    job = await _run(admin, worker, app, source["id"])
    assert job.result is not None and job.result["recovered"] == 1
    assert (await _asset(admin, vm_id))["asset"]["status"] == "active"

    # ---------------------------------------------- PBS
    response = await _post(
        admin,
        "/discovery/sources",
        {
            "name": "pbs",
            "kind": "pbs",
            "base_url": pbs_server.url,
            "token_id": PBS_TOKEN_ID,
            "token_secret": PBS_SECRET,
            "tls_mode": "pinned",
            "tls_fingerprint": pbs_server.fingerprint,
            "interval_minutes": 60,
        },
    )
    assert response.status_code == 201, response.text
    pbs_id = response.json()["id"]
    job = await _run(admin, worker, app, pbs_id)
    assert job.status == JobStatus.SUCCEEDED, job.error
    assert job.result is not None and job.result["backups"] == 2  # 106 ist ignoriert

    vm_backup = _facts(await _asset(admin, vm_id))["backup"]
    assert vm_backup["count"] == 2 and vm_backup["verify"] == "ok"
    assert vm_backup["datastore"] == "main" and vm_backup["protected"] is True
    ct_backup = _facts(await _asset(admin, manual_id))["backup"]
    assert ct_backup["count"] == 1 and ct_backup["verify"] == "none"
    node_facts = _facts(await _asset(admin, node_id))
    assert "backup" not in node_facts

    # Der PBS selbst: Vorschlag über die IP-Adresse des Containers
    pbs_candidate = (await _candidates(admin))["pbs:127.0.0.1:host"]
    assert pbs_candidate["suggested_asset"] is None  # Container hat (noch) keine Discovery-IP
    linked = await _post(
        admin, f"/discovery/candidates/{pbs_candidate['id']}/link", {"asset_id": manual_id}
    )
    assert linked.status_code == 200, linked.text
    ct_detail = await _asset(admin, manual_id)
    assert ct_detail["asset"]["name"] == "PBS-Container"
    assert _facts(ct_detail)["pbs.version"] == "4.0.18-4.0"

    # Gast ohne Sicherung (gelöschte Snapshots) -> count 0
    routes = pbs_routes()
    routes["/api2/json/admin/datastore/main/snapshots"] = []
    pbs_server.routes = routes
    job = await _run(admin, worker, app, pbs_id)
    assert _facts(await _asset(admin, vm_id))["backup"]["count"] == 0


async def test_auto_accept_creates_assets(
    admin: AsyncClient, app: FastAPI, worker: Worker, pve_server: FakeServer
) -> None:
    source = await _create_pve(admin, pve_server, auto_accept=True)
    job = await _run(admin, worker, app, source["id"])
    assert job.status == JobStatus.SUCCEEDED, job.error
    assert job.result is not None and job.result["created"] == 4
    assert await _candidates(admin) == {}
    page = (await admin.get(f"{API}/assets")).json()
    names = {a["name"] for a in page["items"]}
    assert {"pve1", "docker-vm", "pbs", "dns"} <= names


async def test_certificate_change_stops_without_sending_token(
    admin: AsyncClient, app: FastAPI, worker: Worker, pve_server: FakeServer
) -> None:
    source = await _create_pve(admin, pve_server, tls_fingerprint="AB" * 32)
    job = await _run(admin, worker, app, source["id"])
    assert job.status == JobStatus.FAILED
    assert job.attempts == 1  # kein automatischer neuer Versuch
    assert job.error is not None and "Zertifikat" in job.error
    assert pve_server.requests == []
    stored = (await admin.get(f"{API}/discovery/sources/{source['id']}")).json()
    assert stored["last_status"] == "failed"
    assert pve_server.fingerprint in stored["last_message"]


async def test_invalid_token_fails_permanently(
    admin: AsyncClient, app: FastAPI, worker: Worker, pve_server: FakeServer
) -> None:
    pve_server.accepted = set()
    source = await _create_pve(admin, pve_server)
    job = await _run(admin, worker, app, source["id"])
    assert job.status == JobStatus.FAILED
    assert job.error is not None and "Token" in job.error
    async with app.state.session_factory() as db:
        logs = [
            row[0]
            for row in (
                await db.execute(
                    select(AuditEvent.details).where(AuditEvent.action.like("discovery.%"))
                )
            ).all()
        ]
    assert all(PVE_SECRET not in str(d) for d in logs)


async def test_disabled_source_cannot_run(admin: AsyncClient, pve_server: FakeServer) -> None:
    source = await _create_pve(admin, pve_server, enabled=False)
    response = await _post(admin, f"/discovery/sources/{source['id']}/run")
    assert response.status_code == 422


async def test_token_rotation_replaces_secret(
    admin: AsyncClient, app: FastAPI, worker: Worker, pve_server: FakeServer
) -> None:
    source = await _create_pve(admin, pve_server)
    new_secret = "11111111-2222-3333-4444-555555555555"
    pve_server.accepted = {f"PVEAPIToken={PVE_TOKEN_ID}={new_secret}"}
    response = await admin.patch(
        f"{API}/discovery/sources/{source['id']}",
        json={"token_secret": new_secret},
        headers=csrf(admin) | {"If-Match": f'"{source["version"]}"'},
    )
    assert response.status_code == 200, response.text
    job = await _run(admin, worker, app, source["id"])
    assert job.status == JobStatus.SUCCEEDED, job.error


async def test_changes_are_synchronised_and_recorded(
    admin: AsyncClient, app: FastAPI, worker: Worker, pve_server: FakeServer
) -> None:
    source = await _create_pve(admin, pve_server, auto_accept=True)
    await _run(admin, worker, app, source["id"])
    page = (await admin.get(f"{API}/assets", params={"q": "docker-vm"})).json()
    vm_id = next(a["id"] for a in page["items"] if a["name"] == "docker-vm")

    # Neue Schnittstelle, VLAN-Wechsel, IP-Wechsel, Agent abgeschaltet
    routes = pve_routes()
    config = routes["/api2/json/nodes/pve1/qemu/101/config"]
    config["net0"] = "virtio=BC:24:11:00:01:01,bridge=vmbr0,tag=20"
    config["net1"] = "virtio=BC:24:11:00:01:02,bridge=vmbr1"
    config["name"] = "docker-host"
    agent = routes["/api2/json/nodes/pve1/qemu/101/agent/network-get-interfaces"]["result"]
    agent[1]["ip-addresses"][0]["ip-address"] = "192.168.10.51"
    pve_server.routes = routes
    job = await _run(admin, worker, app, source["id"])
    assert job.result is not None and job.result["updated"] >= 1
    detail = await _asset(admin, vm_id)
    assert detail["asset"]["name"] == "docker-host"
    by_name = {i["name"]: i for i in detail["interfaces"]}
    assert by_name["net0"]["vlan_ids"] == [20] and "net1" in by_name
    assert [a["address"] for a in detail["addresses"]] == ["192.168.10.51/24"]
    assert detail["addresses"][0]["is_primary"] is True

    # net1 entfernt, Agent-Eigenschaft fällt weg
    routes = pve_routes()
    routes["/api2/json/nodes/pve1/qemu/101/config"].pop("agent")
    pve_server.routes = routes
    await _run(admin, worker, app, source["id"])
    detail = await _asset(admin, vm_id)
    assert [i["name"] for i in detail["interfaces"]] == ["net0"]
    assert detail["addresses"] == []
    assert _facts(detail)["pve.agent"] is False

    history = (await admin.get(f"{API}/assets/{vm_id}/history")).json()
    actions = {(e["object_type"], e["action"]) for e in history}
    assert {
        ("interface", "deleted"),
        ("ip_address", "deleted"),
        ("ip_address", "created"),
        ("asset", "updated"),
    } <= actions
    # Volatile Werte (Status, Sicherung) erzeugen keine Historie
    assert not any("pve.status" in str(e["changes"]) for e in history)


async def test_summary_and_schedule_labels(
    admin: AsyncClient, app: FastAPI, worker: Worker, pve_server: FakeServer
) -> None:
    source = await _create_pve(admin, pve_server, name="Hauptserver")
    await _run(admin, worker, app, source["id"])
    summary = (await admin.get(f"{API}/system/summary")).json()
    assert summary["pending_candidates"] == 4
    assert summary["missing_assets"] == 0 and summary["failed_sources"] == 0
    status = (await admin.get(f"{API}/system/status")).json()
    labels = {s["name"]: s["label"] for s in status["schedules"]}
    assert labels[f"discovery:{source['id']}"] == "Discovery: Hauptserver"

    pve_server.accepted = set()
    await _run(admin, worker, app, source["id"])
    assert (await admin.get(f"{API}/system/summary")).json()["failed_sources"] == 1
