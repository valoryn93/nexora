"""Phase 8: Home Assistant, Dokumentation, Dienste, Zugangsreferenzen, Hinweise."""

from __future__ import annotations

import json
import uuid
from collections.abc import AsyncIterator
from datetime import timedelta
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from nexora.api.app import create_app
from nexora.core import clock
from nexora.core.config import DiscoverySettings, Settings
from nexora.db.models import AssetFact, Job, JobStatus, RecordSource, Role
from nexora.discovery import homeassistant
from nexora.discovery.http import ApiClient, DiscoveryError, parse_base_url, probe_certificate
from nexora.jobs.worker import Worker
from tests.authhelpers import csrf, logged_in, make_user, reset_users
from tests.fakeproxmox import HA_TOKEN, FakeServer, ha_routes, ha_template

API = "/api/v1"


# ------------------------------------------------------------------ Einheiten


def test_parse_http_only_when_allowed() -> None:
    with pytest.raises(ValueError, match="https://"):
        parse_base_url("http://ha.lan:8123", 8123)
    endpoint = parse_base_url("http://ha.lan", 8123, allow_http=True)
    assert endpoint.url == "http://ha.lan:8123" and not endpoint.tls
    assert parse_base_url("https://ha.lan", 8123, allow_http=True).tls


def test_ha_parsers() -> None:
    assert homeassistant.integrations(["mqtt", "sensor.mqtt", 5, "hue"]) == ["hue", "mqtt"]
    rows = homeassistant.entities(ha_routes()["/api/states"])
    assert [r["entity_id"] for r in rows] == ["light.kueche", "sensor.keller", "sensor.temp_bad"]
    areas, items = homeassistant.devices(ha_template())
    assert areas == ["Bad", "Küche"] and items[0]["name"] == "Thermometer"
    with pytest.raises(ValueError):
        homeassistant.devices("[1]")
    assert homeassistant.authorization_header("x", "abc") == "Bearer abc"


async def test_ha_collector_over_http() -> None:
    server = FakeServer(
        routes=ha_routes(),
        accepted={f"Bearer {HA_TOKEN}"},
        wrap=False,
        tls=False,
        text_routes={"POST /api/template": ha_template()},
    )
    await server.start()
    try:
        with pytest.raises(DiscoveryError, match="kein Zertifikat"):
            await probe_certificate(server.url, default_port=8123, limit=2, allow_loopback=True)
        with pytest.raises(DiscoveryError, match="Zertifikat"):
            ApiClient(
                server.url,
                default_port=8123,
                authorization="x",
                fingerprint="AA" * 32,
                timeout=2,
                max_response_bytes=10**6,
                allow_http=True,
            )
        client = ApiClient(
            server.url,
            default_port=8123,
            authorization=f"Bearer {HA_TOKEN}",
            fingerprint=None,
            timeout=5,
            max_response_bytes=10**6,
            allow_loopback=True,
            path_prefix="/api/",
            allow_http=True,
        )
        logs: list[str] = []

        async def log(message: str, level: str) -> None:
            logs.append(message)

        result = await homeassistant.HomeAssistantCollector(client, log).collect()
    finally:
        await server.stop()
    obs = result.observations[0]
    assert obs.asset_type == "home_assistant" and obs.name == "Home Assistant Zuhause"
    assert obs.external_key == "homeassistant:127.0.0.1:instance"
    assert obs.facts["ha.version"] == "2026.12.1"
    assert obs.facts["ha.integrations"] == ["hue", "mqtt", "sensor", "zha"]
    assert obs.facts["ha.entity_count"] == 3 and obs.facts["ha.unavailable_entities"] == 1
    assert obs.facts["ha.device_count"] == 2 and obs.facts["ha.areas"] == ["Bad", "Küche"]
    assert result.complete is True
    assert any("Klartext" in w for w in result.warnings)
    post = next(r for r in server.requests if r.method == "POST")
    assert json.loads(post.body) == {"template": homeassistant.TEMPLATE}


async def test_ha_template_forbidden_is_partial() -> None:
    server = FakeServer(
        routes=ha_routes(),
        accepted={f"Bearer {HA_TOKEN}"},
        wrap=False,
        tls=False,
        errors={"/api/template": (403, {"message": "Unauthorized"})},
    )
    await server.start()
    try:
        client = ApiClient(
            server.url,
            default_port=8123,
            authorization=f"Bearer {HA_TOKEN}",
            fingerprint=None,
            timeout=5,
            max_response_bytes=10**6,
            allow_loopback=True,
            path_prefix="/api/",
            allow_http=True,
        )

        async def log(message: str, level: str) -> None:
            return None

        result = await homeassistant.HomeAssistantCollector(client, log).collect()
    finally:
        await server.stop()
    assert result.complete is False
    assert "ha.devices" not in result.observations[0].facts
    assert any("Admin" in w for w in result.warnings)


# ------------------------------------------------------------------ API


@pytest.fixture
def docs_settings(migrated_settings: Settings) -> Settings:
    return migrated_settings.model_copy(
        update={"discovery": DiscoverySettings(allow_loopback=True, request_timeout_seconds=5)}
    )


@pytest.fixture
async def app(docs_settings: Settings) -> AsyncIterator[FastAPI]:
    application = create_app(docs_settings)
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


async def _asset(admin: AsyncClient, name: str, asset_type: str, **extra: Any) -> str:
    response = await _post(admin, "/assets", {"name": name, "asset_type": asset_type} | extra)
    assert response.status_code == 201, response.text
    return str(response.json()["asset"]["id"])


async def test_ha_source_end_to_end(
    admin: AsyncClient, app: FastAPI, docs_settings: Settings
) -> None:
    server = FakeServer(
        routes=ha_routes(),
        accepted={f"Bearer {HA_TOKEN}"},
        wrap=False,
        tls=False,
        text_routes={"POST /api/template": ha_template()},
    )
    await server.start()
    try:
        bad = await _post(
            admin,
            "/discovery/sources",
            {
                "name": "ha",
                "kind": "homeassistant",
                "base_url": server.url,
                "token_id": "nexora",
                "token_secret": "kein-jwt",
                "tls_mode": "system_ca",
                "interval_minutes": 0,
            },
        )
        assert bad.status_code == 422
        response = await _post(
            admin,
            "/discovery/sources",
            {
                "name": "ha",
                "kind": "homeassistant",
                "base_url": server.url,
                "token_id": "nexora",
                "token_secret": HA_TOKEN,
                "tls_mode": "system_ca",
                "interval_minutes": 0,
            },
        )
        assert response.status_code == 201, response.text
        source = response.json()
        assert source["tls_mode"] == "none" and source["base_url"].startswith("http://")
        assert (await _post(admin, f"/discovery/sources/{source['id']}/run")).status_code == 202
        worker = Worker(docs_settings, engine=app.state.engine, worker_id="ha-worker")
        assert await worker.run_once() is True
    finally:
        await server.stop()
    async with app.state.session_factory() as db:
        jobs = (await db.execute(select(Job).where(Job.kind == "discovery.run"))).scalars().all()
        assert [j.status for j in jobs] == [JobStatus.SUCCEEDED], [j.error for j in jobs]
    candidates = (await admin.get(f"{API}/discovery/candidates")).json()
    ha = next(c for c in candidates if c["external_key"] == "homeassistant:127.0.0.1:instance")
    accepted = await _post(admin, f"/discovery/candidates/{ha['id']}/accept")
    assert accepted.status_code == 200, accepted.text
    detail = (await admin.get(f"{API}/assets/{accepted.json()['id']}")).json()
    facts = {f["key"]: f["value"] for f in detail["facts"]}
    assert detail["asset"]["asset_type"] == "home_assistant"
    assert facts["ha.device_count"] == 2 and len(facts["ha.entities"]) == 3
    # Wechsel auf https setzt den TLS-Modus zurück
    updated = await admin.patch(
        f"{API}/discovery/sources/{source['id']}",
        json={"base_url": "https://127.0.0.1:8123"},
        headers=csrf(admin) | {"If-Match": f'"{source["version"]}"'},
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["tls_mode"] == "system_ca"


async def test_asset_doc(admin: AsyncClient, reader: AsyncClient) -> None:
    asset_id = await _asset(admin, "nas", "nas")
    empty = await reader.get(f"{API}/assets/{asset_id}/doc")
    assert empty.json() == {"content": "", "updated_at": None, "version": 0}
    url = f"{API}/assets/{asset_id}/doc"
    body = {"content": "# NAS\n\nRAID 1 mit **zwei** Platten."}
    assert (
        await reader.put(url, json=body, headers=csrf(reader) | {"If-Match": '"0"'})
    ).status_code == 403
    saved = await admin.put(url, json=body, headers=csrf(admin) | {"If-Match": '"0"'})
    assert saved.status_code == 200 and saved.json()["version"] == 1
    stale = await admin.put(url, json={"content": "x"}, headers=csrf(admin) | {"If-Match": '"0"'})
    assert stale.status_code == 412
    again = await admin.put(url, json=body, headers=csrf(admin) | {"If-Match": '"1"'})
    assert again.json()["version"] == 1  # unverändert
    assert (await reader.get(f"{API}/assets/{uuid.uuid4()}/doc")).status_code == 404


async def test_services(admin: AsyncClient, reader: AsyncClient) -> None:
    asset_id = await _asset(admin, "web01", "lxc")
    created = await _post(
        admin,
        "/services",
        {
            "asset_id": asset_id,
            "name": "Nextcloud",
            "url": "https://cloud.lan",
            "port": 443,
            "protocol": "https",
        },
    )
    assert created.status_code == 201, created.text
    service = created.json()
    assert service["asset"]["name"] == "web01"
    duplicate = await _post(admin, "/services", {"asset_id": asset_id, "name": "Nextcloud"})
    assert duplicate.status_code == 409
    for bad in (
        {"url": "javascript:alert(1)"},
        {"port": 70000},
        {"protocol": "ftp"},
        {"url": "https://user:pw@host"},
    ):
        response = await _post(admin, "/services", {"asset_id": asset_id, "name": "X"} | bad)
        assert response.status_code == 422, bad
    assert (
        await _post(reader, "/services", {"asset_id": asset_id, "name": "Y"})
    ).status_code == 403
    patched = await admin.patch(
        f"{API}/services/{service['id']}",
        json={"port": 8443},
        headers=csrf(admin) | {"If-Match": '"1"'},
    )
    assert patched.status_code == 200 and patched.json()["port"] == 8443
    listed = (await reader.get(f"{API}/services", params={"asset_id": asset_id})).json()
    assert [s["name"] for s in listed] == ["Nextcloud"]
    response = await admin.delete(f"{API}/services/{service['id']}", headers=csrf(admin))
    assert response.status_code == 204
    assert (await reader.get(f"{API}/services")).json() == []


async def test_access_refs_never_store_passwords(admin: AsyncClient, reader: AsyncClient) -> None:
    asset_id = await _asset(admin, "opnsense", "firewall")
    created = await _post(
        admin,
        "/access-refs",
        {
            "asset_id": asset_id,
            "name": "Web-Oberfläche",
            "username": "root",
            "url": "https://fw.lan",
            "storage_location": "Vaultwarden › Homelab › OPNsense",
        },
    )
    assert created.status_code == 201, created.text
    for notes in ("Passwort: geheim123", "pw=x", "PIN: 1234", "kennwort = abc"):
        response = await _post(admin, "/access-refs", {"name": "x", "notes": notes})
        if notes == "pw=x":
            assert response.status_code == 201  # „pw“ allein ist kein Hinweis
        else:
            assert response.status_code == 422, notes
            assert "verschlüsselt" in response.json()["detail"]
    general = await _post(
        admin, "/access-refs", {"name": "Router-Zugang", "notes": "Aufkleber am Gerät"}
    )
    assert general.json()["asset"] is None
    refs = (await reader.get(f"{API}/access-refs", params={"asset_id": asset_id})).json()
    assert len(refs) == 1 and refs[0]["storage_location"].startswith("Vaultwarden")
    assert "password" not in refs[0]
    patched = await admin.patch(
        f"{API}/access-refs/{refs[0]['id']}",
        json={"notes": "Passwort: x"},
        headers=csrf(admin) | {"If-Match": '"1"'},
    )
    assert patched.status_code == 422
    response = await admin.delete(f"{API}/access-refs/{refs[0]['id']}", headers=csrf(admin))
    assert response.status_code == 204


async def test_warnings(admin: AsyncClient, reader: AsyncClient, app: FastAPI) -> None:
    node = await _asset(admin, "pve1", "pve_node")
    pbs = await _asset(admin, "pbs", "pbs", parent_id=node)
    old = await _asset(admin, "alt", "lxc", parent_id=node)
    none = await _asset(admin, "ohne", "vm", parent_id=node)
    fine = await _asset(admin, "gut", "lxc", parent_id=node)
    now = clock.utcnow()
    facts: dict[str, dict[str, Any]] = {
        old: {
            "backup": {
                "count": 3,
                "last_at": (now - timedelta(days=10)).isoformat(),
                "verify": "failed",
            }
        },
        none: {
            "backup": {"count": 0, "last_at": None, "verify": "none"},
            "system.failed_services": 2,
        },
        fine: {
            "backup": {"count": 5, "last_at": now.isoformat(), "verify": "ok"},
            "system.security_updates": 4,
        },
    }
    async with app.state.session_factory() as db:
        for asset_id, values in facts.items():
            for key, value in values.items():
                db.add(
                    AssetFact(
                        asset_id=uuid.UUID(asset_id),
                        key=key,
                        value=value,
                        source=RecordSource.DISCOVERY,
                    )
                )
        await db.commit()
    warnings = (await reader.get(f"{API}/warnings")).json()
    codes = {(w["code"], w["asset_name"]) for w in warnings}
    assert codes == {
        ("pbs_same_host", "pbs"),
        ("backup_old", "alt"),
        ("backup_verify_failed", "alt"),
        ("backup_missing", "ohne"),
        ("failed_services", "ohne"),
        ("security_updates", "gut"),
    }
    assert warnings[0]["severity"] == "critical"
    assert any(w["asset_id"] == pbs for w in warnings)


async def test_access_passwords_encrypted_and_permission(
    admin: AsyncClient, reader: AsyncClient, app: FastAPI
) -> None:
    from nexora.db.models import AccessRef, AuditEvent, Secret, User

    created = await _post(
        admin,
        "/access-refs",
        {"name": "Proxmox root", "username": "root", "password": "S3hr-geheim!"},
    )
    assert created.status_code == 201, created.text
    ref = created.json()
    assert ref["has_password"] is True and "password" not in ref
    listed = (await reader.get(f"{API}/access-refs")).json()
    assert "S3hr-geheim!" not in str(listed) and listed[0]["has_password"] is True

    # Verschlüsselt in der Datenbank
    async with app.state.session_factory() as db:
        row = await db.get(AccessRef, uuid.UUID(ref["id"]))
        assert row is not None and row.password_secret_id is not None
        secret = await db.get(Secret, row.password_secret_id)
        assert secret is not None and b"S3hr-geheim!" not in bytes(secret.ciphertext)
        first_secret = row.password_secret_id

    # Ohne das Recht: weder Admin noch Read-only darf abrufen
    url = f"{API}/access-refs/{ref['id']}/reveal"
    assert (await admin.post(url, headers=csrf(admin))).status_code == 403
    assert (await reader.post(url, headers=csrf(reader))).status_code == 403
    assert (await reader.post(url)).status_code == 403  # ohne CSRF-Token

    # Recht je Benutzer vergeben – hier dem Read-only-Benutzer
    users = (await admin.get(f"{API}/users")).json()
    leser = next(u for u in users if u["username"] == "leser")
    assert leser["can_reveal_secrets"] is False
    patched = await admin.patch(
        f"{API}/users/{leser['id']}",
        json={"can_reveal_secrets": True},
        headers=csrf(admin) | {"If-Match": f'"{leser["version"]}"'},
    )
    assert patched.status_code == 200 and patched.json()["can_reveal_secrets"] is True
    assert (await reader.get(f"{API}/auth/me")).json()["can_reveal_secrets"] is True
    revealed = await reader.post(url, headers=csrf(reader))
    assert revealed.status_code == 200 and revealed.json() == {"password": "S3hr-geheim!"}
    assert revealed.headers["cache-control"] == "no-store"
    # Read-only darf weiterhin nichts ändern
    assert (
        await reader.patch(
            f"{API}/access-refs/{ref['id']}",
            json={"password": "x"},
            headers=csrf(reader) | {"If-Match": '"1"'},
        )
    ).status_code == 403

    async with app.state.session_factory() as db:
        events = (
            (
                await db.execute(
                    select(AuditEvent).where(AuditEvent.action == "access_ref.password_revealed")
                )
            )
            .scalars()
            .all()
        )
        assert len(events) == 1 and "S3hr-geheim!" not in str(events[0].details)
        user = await db.get(User, uuid.UUID(leser["id"]))
        assert user is not None and user.can_reveal_secrets

    # Passwort ändern ersetzt das Geheimnis, Entfernen löscht es
    changed = await admin.patch(
        f"{API}/access-refs/{ref['id']}",
        json={"password": "neu-123"},
        headers=csrf(admin) | {"If-Match": '"1"'},
    )
    assert changed.status_code == 200 and changed.json()["version"] == 2
    assert (await reader.post(url, headers=csrf(reader))).json()["password"] == "neu-123"
    async with app.state.session_factory() as db:
        assert await db.get(Secret, first_secret) is None
    removed = await admin.patch(
        f"{API}/access-refs/{ref['id']}",
        json={"remove_password": True},
        headers=csrf(admin) | {"If-Match": '"2"'},
    )
    assert removed.json()["has_password"] is False
    assert (await reader.post(url, headers=csrf(reader))).status_code == 404

    # Löschen entfernt auch das Geheimnis
    with_pw = (await _post(admin, "/access-refs", {"name": "NAS", "password": "x"})).json()
    async with app.state.session_factory() as db:
        stored = await db.get(AccessRef, uuid.UUID(with_pw["id"]))
        assert stored is not None
        secret_id = stored.password_secret_id
    assert (
        await admin.delete(f"{API}/access-refs/{with_pw['id']}", headers=csrf(admin))
    ).status_code == 204
    async with app.state.session_factory() as db:
        assert secret_id is not None and await db.get(Secret, secret_id) is None
    too_long = await _post(admin, "/access-refs", {"name": "x", "password": "a" * 1001})
    assert too_long.status_code == 422
