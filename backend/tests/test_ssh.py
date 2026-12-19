"""SSH-Discovery Ende-zu-Ende (API, Job im Worker, PostgreSQL, Test-SSH-Server) sowie
Freigabe in Mengen, Unterordnung der Gäste und Netzwerkdaten der Asset-Übersicht."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from nexora.api.app import create_app
from nexora.core.config import DiscoverySettings, Settings, SshSettings
from nexora.db.models import AuditEvent, ChangeEvent, Job, JobStatus, Role
from nexora.jobs.worker import Worker
from tests.authhelpers import csrf, logged_in, make_user, reset_users
from tests.fakeproxmox import PVE_SECRET, PVE_TOKEN_ID, FakeServer, pve_auth, pve_routes
from tests.fakessh import FakeSshServer

API = "/api/v1"


@pytest.fixture
def ssh_settings(migrated_settings: Settings, tmp_path: Path) -> Settings:
    conf = tmp_path / "install.conf"
    conf.write_text("HOSTNAME=nexora.lan\nADDRESS=192.168.10.30\n")
    return migrated_settings.model_copy(
        update={
            "discovery": DiscoverySettings(allow_loopback=True, request_timeout_seconds=5),
            "ssh": SshSettings(
                connect_timeout_seconds=5, command_timeout_seconds=10, install_conf=conf
            ),
        }
    )


@pytest.fixture
async def app(ssh_settings: Settings) -> AsyncIterator[FastAPI]:
    application = create_app(ssh_settings)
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
def worker(ssh_settings: Settings, app: FastAPI) -> Worker:
    return Worker(ssh_settings, engine=app.state.engine, worker_id="ssh-worker")


@pytest.fixture
async def sshd() -> AsyncIterator[FakeSshServer]:
    fake = FakeSshServer()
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


async def _asset(admin: AsyncClient, name: str, asset_type: str = "server") -> str:
    response = await _post(admin, "/assets", {"name": name, "asset_type": asset_type})
    assert response.status_code == 201, response.text
    asset_id: str = response.json()["asset"]["id"]
    return asset_id


async def _target(admin: AsyncClient, asset_id: str, sshd: FakeSshServer) -> dict[str, Any]:
    response = await _post(admin, "/ssh/targets/enable", {"asset_ids": [asset_id], "enabled": True})
    assert response.status_code == 200, response.text
    target = response.json()[0]
    response = await admin.patch(
        f"{API}/ssh/targets/{asset_id}",
        json={"address": "127.0.0.1", "port": sshd.port},
        headers=csrf(admin) | {"If-Match": f'"{target["version"]}"'},
    )
    assert response.status_code == 200, response.text
    data: dict[str, Any] = response.json()
    return data


def _facts(detail: dict[str, Any]) -> dict[str, Any]:
    return {f["key"]: f["value"] for f in detail["facts"]}


# ------------------------------------------------------------------ SSH


async def test_identity_and_setup_script(admin: AsyncClient, app: FastAPI) -> None:
    assert (await admin.get(f"{API}/ssh/identity")).json() is None
    setup = (await admin.get(f"{API}/ssh/setup")).json()
    assert setup["script"] is None and setup["default_source"] == "192.168.10.30"

    created = (await _post(admin, "/ssh/identity", {})).json()
    assert created["public_key"].startswith("ssh-ed25519 ") and created["fingerprint"].startswith(
        "SHA256:"
    )
    assert (await _post(admin, "/ssh/identity", {})).status_code == 409

    setup = (await admin.get(f"{API}/ssh/setup")).json()
    assert f"PUBKEY='{created['public_key']}'" in setup["script"]
    assert "SOURCE='192.168.10.30'" in setup["script"]
    custom = (await admin.get(f"{API}/ssh/setup", params={"source": "192.168.10.0/24"})).json()
    assert "SOURCE='192.168.10.0/24'" in custom["script"]
    bad = await admin.get(f"{API}/ssh/setup", params={"source": "x'; rm -rf /"})
    assert bad.status_code == 422

    rotated = (await _post(admin, "/ssh/identity", {"rotate": True})).json()
    assert rotated["fingerprint"] != created["fingerprint"]
    async with app.state.session_factory() as db:
        events = (
            (await db.execute(select(AuditEvent.action).where(AuditEvent.action.like("ssh.key%"))))
            .scalars()
            .all()
        )
        assert sorted(events) == ["ssh.key_created", "ssh.key_rotated"]


async def test_setup_script_one_command_download(admin: AsyncClient, app: FastAPI) -> None:
    import hashlib

    assert (await admin.get(f"{API}/ssh/setup")).json()["token"] is None
    await _post(admin, "/ssh/identity", {})
    setup = (await admin.get(f"{API}/ssh/setup")).json()
    token, digest = setup["token"], setup["script_sha256"]
    assert len(token) == 64 and digest == hashlib.sha256(setup["script"].encode()).hexdigest()

    # Abruf ohne Anmeldung, nur mit dem Token
    anonymous = AsyncClient(
        transport=ASGITransport(app=app, raise_app_exceptions=False), base_url="https://testserver"
    )
    url = f"{API}/ssh/setup.sh"
    ok = await anonymous.get(url, params={"source": setup["source"], "token": token})
    assert ok.status_code == 200 and ok.text == setup["script"]
    assert ok.headers["cache-control"] == "no-store"
    assert hashlib.sha256(ok.content).hexdigest() == digest

    # falsches Token, andere Adresse, ungültige Adresse, kein Token
    assert (
        await anonymous.get(url, params={"source": setup["source"], "token": "0" * 64})
    ).status_code == 404
    assert (
        await anonymous.get(url, params={"source": "192.168.10.99", "token": token})
    ).status_code == 404
    assert (
        await anonymous.get(url, params={"source": "x'; id", "token": token})
    ).status_code == 404
    assert (await anonymous.get(url, params={"source": setup["source"]})).status_code == 422

    # nach dem Schlüsselwechsel ist das alte Token wertlos
    await _post(admin, "/ssh/identity", {"rotate": True})
    stale = await anonymous.get(url, params={"source": setup["source"], "token": token})
    assert stale.status_code == 404
    await anonymous.aclose()


async def test_full_ssh_flow(
    admin: AsyncClient, app: FastAPI, worker: Worker, sshd: FakeSshServer
) -> None:
    identity = (await _post(admin, "/ssh/identity", {})).json()
    sshd.authorize(identity["public_key"])
    asset_id = await _asset(admin, "web01")
    target = await _target(admin, asset_id, sshd)
    assert target["enabled"] and target["effective_address"] == "127.0.0.1"

    # Erster Kontakt: nur Hostkey lesen, keine Anmeldung
    run = await _post(admin, f"/ssh/targets/{asset_id}/run")
    assert run.status_code == 202
    job = await _job(app, worker, run.json()["job_id"])
    assert job.status == JobStatus.SUCCEEDED and job.result == {
        "status": "hostkey",
        "fingerprint": sshd.fingerprint,
    }
    assert sshd.auth_attempts == 0
    target = (await admin.get(f"{API}/assets/{asset_id}/ssh")).json()
    assert target["last_status"] == "hostkey" and target["pending_fingerprint"] == sshd.fingerprint

    # Falscher Fingerabdruck wird nicht bestätigt
    wrong = await _post(
        admin,
        f"/ssh/targets/{asset_id}/confirm-hostkey",
        {"fingerprint": "SHA256:falschfalschfalsch"},
    )
    assert wrong.status_code == 409
    confirmed = await _post(
        admin, f"/ssh/targets/{asset_id}/confirm-hostkey", {"fingerprint": sshd.fingerprint}
    )
    assert confirmed.json()["host_key_fingerprint"] == sshd.fingerprint

    run = await _post(admin, f"/ssh/targets/{asset_id}/run")
    job = await _job(app, worker, run.json()["job_id"])
    assert job.status == JobStatus.SUCCEEDED, job.error
    assert job.result is not None and job.result["status"] == "succeeded"
    assert job.result["packages"] == {"added": 5, "removed": 0, "updated": 0}

    detail = (await admin.get(f"{API}/assets/{asset_id}")).json()
    facts = _facts(detail)
    assert facts["system.os_name"] == "Debian GNU/Linux 13 (trixie)"
    assert facts["system.security_updates"] == 2
    assert facts["docker.compose_projects"] == ["shop"]
    assert detail["asset"]["hostname"] == "web01.lan"
    assert detail["asset"]["name"] == "web01"
    assert [i["name"] for i in detail["interfaces"]] == ["eth0"]
    network = detail["network"]
    assert network["primary_address"] == "192.168.10.40"
    assert network["subnet_mask"] == "255.255.255.0" and network["prefix_length"] == 24
    assert network["subnet"] == "192.168.10.0/24"
    assert network["gateway"] == "192.168.10.1" and network["gateway_source"] == "system"
    assert network["dns_servers"] == ["192.168.10.53", "1.1.1.1"]

    packages = (
        await admin.get(f"{API}/assets/{asset_id}/packages", params={"upgradable": True})
    ).json()
    assert {p["name"] for p in packages} == {"openssl", "libssl3t64", "tzdata"}
    assert next(p for p in packages if p["name"] == "openssl")["security"] is True
    assert (
        len((await admin.get(f"{API}/assets/{asset_id}/packages", params={"q": "ngi"})).json()) == 1
    )

    # Paketänderung landet zusammengefasst in der Historie
    from nexora.ssh import collector as c

    sshd.commands[c.CMD_DPKG] = (
        sshd.commands[c.CMD_DPKG][0]
        .replace("nginx\t1.26.3-3", "nginx\t1.26.3-4")
        .replace("tzdata\t2025b-4\tall\tii \n", "")
        + "curl\t8.14.1-2\tamd64\tii \n",
        0,
    )
    run = await _post(admin, f"/ssh/targets/{asset_id}/run")
    job = await _job(app, worker, run.json()["job_id"])
    assert job.result is not None
    assert job.result["packages"] == {"added": 1, "removed": 1, "updated": 1}
    async with app.state.session_factory() as db:
        event = (
            await db.execute(
                select(ChangeEvent).where(
                    ChangeEvent.object_type == "packages", ChangeEvent.action == "updated"
                )
            )
        ).scalar_one()
        assert event.changes["updated"] == ["nginx 1.26.3-3 → 1.26.3-4"]
        assert event.changes["added"] == ["curl 8.14.1-2"]

    # Hostkey ändert sich -> keine Anmeldung, neuer Schlüssel wartet auf Bestätigung
    await sshd.restart_with_new_key()
    sshd.executed.clear()
    attempts = sshd.auth_attempts
    run = await _post(admin, f"/ssh/targets/{asset_id}/run")
    job = await _job(app, worker, run.json()["job_id"])
    assert job.status == JobStatus.FAILED and job.attempts == 1
    assert sshd.executed == [] and sshd.auth_attempts == attempts
    target = (await admin.get(f"{API}/assets/{asset_id}/ssh")).json()
    assert target["last_status"] == "hostkey"
    assert target["pending_fingerprint"] == sshd.fingerprint
    assert target["host_key_fingerprint"] != sshd.fingerprint


async def test_ssh_on_proxmox_guest_keeps_proxmox_data(
    admin: AsyncClient, app: FastAPI, worker: Worker, sshd: FakeSshServer
) -> None:
    """Bei Gästen aus Proxmox ergänzt SSH nur Eigenschaften und Pakete."""
    pve = FakeServer(routes=pve_routes(), accepted={pve_auth()})
    await pve.start()
    try:
        source = (
            await _post(
                admin,
                "/discovery/sources",
                {
                    "name": "pve1",
                    "kind": "pve",
                    "base_url": pve.url,
                    "token_id": PVE_TOKEN_ID,
                    "token_secret": PVE_SECRET,
                    "tls_mode": "pinned",
                    "tls_fingerprint": pve.fingerprint,
                    "auto_accept": True,
                },
            )
        ).json()
        run = await _post(admin, f"/discovery/sources/{source['id']}/run")
        await _job(app, worker, run.json()["job_id"])
    finally:
        await pve.stop()
    page = (await admin.get(f"{API}/assets", params={"q": "pbs"})).json()
    guest_id = next(a["id"] for a in page["items"] if a["name"] == "pbs")
    before = (await admin.get(f"{API}/assets/{guest_id}")).json()
    assert before["network"]["gateway"] == "192.168.10.1"
    assert before["network"]["gateway_source"] == "pve"

    identity = (await _post(admin, "/ssh/identity", {})).json()
    sshd.authorize(identity["public_key"])
    await _target(admin, guest_id, sshd)
    for _ in range(2):  # Hostkey lesen, bestätigen, abfragen
        run = await _post(admin, f"/ssh/targets/{guest_id}/run")
        await _job(app, worker, run.json()["job_id"])
        await _post(
            admin, f"/ssh/targets/{guest_id}/confirm-hostkey", {"fingerprint": sshd.fingerprint}
        )
    after = (await admin.get(f"{API}/assets/{guest_id}")).json()
    assert [i["name"] for i in after["interfaces"]] == [i["name"] for i in before["interfaces"]]
    assert after["asset"]["hostname"] == "pbs"
    facts = _facts(after)
    assert facts["system.os_name"].startswith("Debian") and facts["pve.vmid"] == 105
    assert after["network"]["gateway_source"] == "system"


async def test_ssh_permissions_and_validation(
    admin: AsyncClient, reader: AsyncClient, app: FastAPI
) -> None:
    asset_id = await _asset(admin, "srv")
    switch_id = await _asset(admin, "sw1", "switch")
    assert (await reader.get(f"{API}/ssh/targets")).status_code == 200
    assert (await reader.get(f"{API}/ssh/identity")).status_code == 200
    assert (await reader.get(f"{API}/ssh/setup")).status_code == 403
    for path, body in (
        ("/ssh/identity", {}),
        ("/ssh/targets/enable", {"asset_ids": [asset_id], "enabled": True}),
        ("/ssh/run-all", None),
        (f"/ssh/targets/{asset_id}/run", None),
        (f"/ssh/targets/{asset_id}/confirm-hostkey", {"fingerprint": "SHA256:abcdefghijk"}),
    ):
        assert (await _post(reader, path, body)).status_code == 403, path
    response = await _post(
        admin, "/ssh/targets/enable", {"asset_ids": [switch_id], "enabled": True}
    )
    assert response.status_code == 422
    targets = (await admin.get(f"{API}/ssh/targets")).json()
    assert asset_id in {t["asset"]["id"] for t in targets}
    assert switch_id not in {t["asset"]["id"] for t in targets}

    # Ohne Schlüssel scheitert die Abfrage endgültig
    await _post(admin, "/ssh/targets/enable", {"asset_ids": [asset_id], "enabled": True})
    worker = Worker(app.state.settings, engine=app.state.engine, worker_id="w-ssh")
    run = await _post(admin, f"/ssh/targets/{asset_id}/run")
    job = await _job(app, worker, run.json()["job_id"])
    assert job.status == JobStatus.FAILED and job.error is not None
    assert "Adresse" in job.error or "Schlüssel" in job.error

    settings = await admin.patch(
        f"{API}/ssh/settings", json={"interval_minutes": 5}, headers=csrf(admin)
    )
    assert settings.status_code == 422
    settings = await admin.patch(
        f"{API}/ssh/settings", json={"interval_minutes": 0}, headers=csrf(admin)
    )
    assert settings.json()["interval_minutes"] == 0
    settings = await admin.patch(
        f"{API}/ssh/settings", json={"interval_minutes": 120}, headers=csrf(admin)
    )
    assert settings.json()["interval_minutes"] == 120


async def test_run_all_dispatch(
    admin: AsyncClient, app: FastAPI, worker: Worker, sshd: FakeSshServer
) -> None:
    await _post(admin, "/ssh/identity", {})
    ids = [await _asset(admin, f"srv{i}") for i in range(3)]
    response = await _post(admin, "/ssh/targets/enable", {"asset_ids": ids, "enabled": True})
    assert len(response.json()) == 3
    await _post(admin, "/ssh/targets/enable", {"asset_ids": ids[:1], "enabled": False})
    result = (await _post(admin, "/ssh/run-all")).json()
    assert result["enqueued"] == 2
    assert (await _post(admin, "/ssh/run-all")).json()["enqueued"] == 0


async def test_unauthorized_key_reports_setup_hint(
    admin: AsyncClient, app: FastAPI, worker: Worker, sshd: FakeSshServer
) -> None:
    await _post(admin, "/ssh/identity", {})
    asset_id = await _asset(admin, "fremd")
    await _target(admin, asset_id, sshd)
    run = await _post(admin, f"/ssh/targets/{asset_id}/run")
    await _job(app, worker, run.json()["job_id"])
    await _post(
        admin, f"/ssh/targets/{asset_id}/confirm-hostkey", {"fingerprint": sshd.fingerprint}
    )
    run = await _post(admin, f"/ssh/targets/{asset_id}/run")
    job = await _job(app, worker, run.json()["job_id"])
    assert job.status == JobStatus.FAILED and job.attempts == 1
    target = (await admin.get(f"{API}/assets/{asset_id}/ssh")).json()
    assert target["last_status"] == "failed" and "Setup-Skript" in target["last_message"]


# ------------------------------------------------------------------ Änderungswünsche


async def test_bulk_accept_adopts_guests_and_ignores(
    admin: AsyncClient, app: FastAPI, worker: Worker
) -> None:
    pve = FakeServer(routes=pve_routes(), accepted={pve_auth()})
    await pve.start()
    try:
        source = (
            await _post(
                admin,
                "/discovery/sources",
                {
                    "name": "pve1",
                    "kind": "pve",
                    "base_url": pve.url,
                    "token_id": PVE_TOKEN_ID,
                    "token_secret": PVE_SECRET,
                    "tls_mode": "pinned",
                    "tls_fingerprint": pve.fingerprint,
                },
            )
        ).json()
        run = await _post(admin, f"/discovery/sources/{source['id']}/run")
        await _job(app, worker, run.json()["job_id"])
    finally:
        await pve.stop()
    candidates = {
        c["external_key"]: c for c in (await admin.get(f"{API}/discovery/candidates")).json()
    }
    # Erst einen Gast einzeln übernehmen (Knoten noch unbekannt -> ohne Elternteil)
    single = await _post(
        admin, f"/discovery/candidates/{candidates['pve:pve1:lxc:105']['id']}/accept"
    )
    ct_id = single.json()["id"]
    assert (await admin.get(f"{API}/assets/{ct_id}")).json()["parent"] is None

    rest = [
        c["id"]
        for k, c in candidates.items()
        if k != "pve:pve1:lxc:106" and k != "pve:pve1:lxc:105"
    ]
    bogus = str(uuid.uuid4())
    response = await _post(
        admin, "/discovery/candidates/bulk", {"action": "accept", "ids": [*rest, bogus]}
    )
    assert response.status_code == 200, response.text
    results = response.json()
    assert [r["ok"] for r in results].count(True) == 2
    assert next(r for r in results if r["id"] == bogus)["ok"] is False
    node = next(r for r in results if r.get("name") == "pve1")
    vm = next(r for r in results if r.get("name") == "docker-vm")
    # Knoten zuerst: die VM hängt sofort darunter, der zuvor übernommene Container ebenfalls
    assert (await admin.get(f"{API}/assets/{vm['asset_id']}")).json()["parent"]["id"] == node[
        "asset_id"
    ]
    ct = (await admin.get(f"{API}/assets/{ct_id}")).json()
    assert ct["parent"]["id"] == node["asset_id"]
    children = {
        c["name"] for c in (await admin.get(f"{API}/assets/{node['asset_id']}")).json()["children"]
    }
    assert children == {"docker-vm", "pbs"}

    response = await _post(
        admin,
        "/discovery/candidates/bulk",
        {"action": "ignore", "ids": [candidates["pve:pve1:lxc:106"]["id"]]},
    )
    assert response.json()[0]["ok"] is True
    assert (await admin.get(f"{API}/discovery/candidates")).json() == []
    assert (
        len((await admin.get(f"{API}/discovery/candidates", params={"status": "ignored"})).json())
        == 1
    )


async def test_network_summary_falls_back_to_network(admin: AsyncClient) -> None:
    response = await _post(
        admin,
        "/networks",
        {
            "name": "LAN",
            "cidr": "10.20.0.0/24",
            "gateway": "10.20.0.1",
            "dns_servers": ["10.20.0.53", "10.20.0.53", "9.9.9.9"],
        },
    )
    assert response.status_code == 201, response.text
    assert response.json()["dns_servers"] == ["10.20.0.53", "9.9.9.9"]
    bad = await _post(
        admin, "/networks", {"name": "X", "cidr": "10.30.0.0/24", "dns_servers": ["kein-dns"]}
    )
    assert bad.status_code == 422
    asset_id = await _asset(admin, "drucker-pc")
    iface = await _post(admin, f"/assets/{asset_id}/interfaces", {"name": "eth0"})
    address = await _post(
        admin,
        f"/interfaces/{iface.json()['id']}/addresses",
        {"address": "10.20.0.7/24", "is_primary": True},
    )
    assert address.status_code == 201, address.text
    network = (await admin.get(f"{API}/assets/{asset_id}")).json()["network"]
    assert network["primary_address"] == "10.20.0.7"
    assert network["network"]["name"] == "LAN" and network["subnet"] == "10.20.0.0/24"
    assert network["gateway"] == "10.20.0.1" and network["gateway_source"] == "network"
    assert network["dns_servers"] == ["10.20.0.53", "9.9.9.9"]
    assert network["dns_source"] == "network"
    empty = (await admin.get(f"{API}/assets/{await _asset(admin, 'leer')}")).json()["network"]
    assert empty["primary_address"] is None and empty["gateway"] is None
