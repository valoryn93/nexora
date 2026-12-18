"""Bedienung 1.0.0: Assetliste mit Zusatzangaben, Statusampel, globale Suche,
Zugang kopieren, alle Quellen abfragen, Kennzahlen der Übersicht."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from datetime import timedelta
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select

from nexora.api.app import create_app
from nexora.core import clock
from nexora.core.config import Settings
from nexora.db.models import (
    AccessRef,
    Asset,
    AssetFact,
    AssetStatus,
    AuditEvent,
    DiscoverySource,
    Job,
    RecordSource,
    Role,
    Secret,
    TlsMode,
)
from nexora.db.models.discovery import SourceKind
from nexora.services.assets import health
from tests.authhelpers import csrf, logged_in, make_user, reset_users

API = "/api/v1"


@pytest.fixture
async def app(migrated_settings: Settings) -> AsyncIterator[FastAPI]:
    application = create_app(migrated_settings)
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


async def _address(admin: AsyncClient, asset_id: str, iface: str, address: str) -> None:
    created = await _post(admin, f"/assets/{asset_id}/interfaces", {"name": iface})
    assert created.status_code == 201, created.text
    added = await _post(
        admin,
        f"/interfaces/{created.json()['id']}/addresses",
        {"address": address, "is_primary": True},
    )
    assert added.status_code == 201, added.text


# ------------------------------------------------------------------ Statusampel


def test_health_rules() -> None:
    now = clock.utcnow()
    asset = Asset(name="x", status=AssetStatus.ACTIVE, last_seen_at=None)
    assert health(asset, now) == "unknown"
    asset.last_seen_at = now - timedelta(hours=2)
    assert health(asset, now) == "ok"
    asset.last_seen_at = now - timedelta(hours=30)
    assert health(asset, now) == "stale"
    asset.status = AssetStatus.MISSING
    assert health(asset, now) == "missing"
    asset.status = AssetStatus.INACTIVE
    assert health(asset, now) == "inactive"


# ------------------------------------------------------------------ Assetliste


async def test_asset_list_has_address_os_host_and_health(
    admin: AsyncClient, reader: AsyncClient, app: FastAPI
) -> None:
    host = await _asset(admin, "pve1", "pve_node")
    guest = await _asset(admin, "web01", "lxc", parent_id=host)
    await _address(admin, guest, "eth0", "192.168.10.40/24")
    async with app.state.session_factory() as db:
        db.add(
            AssetFact(
                asset_id=uuid.UUID(guest),
                key="system.os_name",
                value="Debian GNU/Linux 13 (trixie)",
                source=RecordSource.DISCOVERY,
            )
        )
        row = await db.get(Asset, uuid.UUID(guest))
        assert row is not None
        row.last_seen_at = clock.utcnow()
        await db.commit()

    items = {a["name"]: a for a in (await reader.get(f"{API}/assets")).json()["items"]}
    assert items["web01"]["primary_address"] == "192.168.10.40"
    assert items["web01"]["os"] == "Debian 13"
    assert items["web01"]["parent_name"] == "pve1"
    assert items["web01"]["health"] == "ok"
    assert items["pve1"]["os"] == "Proxmox VE"
    assert items["pve1"]["health"] == "unknown"
    assert items["pve1"]["primary_address"] is None

    summary = (await reader.get(f"{API}/system/summary")).json()
    assert summary["health_counts"] == {"ok": 1, "unknown": 1}
    assert summary["sources"] == 0 and summary["reports"] == 0


# ------------------------------------------------------------------ Suche


async def test_global_search(admin: AsyncClient, reader: AsyncClient) -> None:
    pve = await _asset(admin, "pve-keller", "pve_node")
    await _address(admin, pve, "vmbr0", "192.168.10.2/24")
    assert (
        await _post(
            admin,
            "/networks",
            {"name": "Keller-LAN", "cidr": "192.168.10.0/24"},
        )
    ).status_code == 201
    assert (
        await _post(
            admin,
            "/services",
            {"asset_id": pve, "name": "Keller-Oberfläche", "url": "https://pve.lan:8006"},
        )
    ).status_code == 201
    assert (
        await _post(
            admin,
            "/access-refs",
            {"asset_id": pve, "name": "Keller root", "username": "root", "password": "Geheim-123!"},
        )
    ).status_code == 201

    found = (await reader.get(f"{API}/search", params={"q": "keller"})).json()
    assert [a["name"] for a in found["assets"]] == ["pve-keller"]
    assert found["assets"][0]["primary_address"] == "192.168.10.2"
    assert [n["name"] for n in found["networks"]] == ["Keller-LAN"]
    assert [s["asset_name"] for s in found["services"]] == ["pve-keller"]
    assert [z["name"] for z in found["access"]] == ["Keller root"]
    # Passwörter tauchen nie auf
    assert "Geheim-123!" not in str(found) and "password" not in str(found)

    by_ip = (await reader.get(f"{API}/search", params={"q": "192.168.10.2"})).json()
    assert [a["name"] for a in by_ip["assets"]] == ["pve-keller"]
    # Platzhalterzeichen werden wörtlich gesucht, nicht als Muster
    assert (await reader.get(f"{API}/search", params={"q": "%_"})).json()["assets"] == []
    # Leerzeichen allein ergeben keine Vollliste
    blank = (await reader.get(f"{API}/search", params={"q": "   "})).json()
    assert blank == {
        "assets": [],
        "networks": [],
        "services": [],
        "access": [],
        "records": [],
        "sites": [],
    }
    assert (await reader.get(f"{API}/search", params={"q": "k"})).status_code == 422


async def test_search_requires_login(app: FastAPI) -> None:
    async with AsyncClient(
        transport=ASGITransport(app=app, raise_app_exceptions=False), base_url="https://testserver"
    ) as anonymous:
        assert (await anonymous.get(f"{API}/search", params={"q": "pve"})).status_code == 401


# ------------------------------------------------------------------ Zugang kopieren


async def test_copy_access_with_encrypted_password(
    admin: AsyncClient, reader: AsyncClient, app: FastAPI
) -> None:
    one = await _asset(admin, "ct1", "lxc")
    two = await _asset(admin, "ct2", "lxc")
    three = await _asset(admin, "ct3", "lxc")
    created = await _post(
        admin,
        "/access-refs",
        {"asset_id": one, "name": "Admin", "username": "root", "password": "Kopier-Mich-1!"},
    )
    ref = created.json()
    url = f"/access-refs/{ref['id']}/copy"

    # Read-only darf nicht kopieren
    assert (await _post(reader, url, {"asset_ids": [two]})).status_code == 403
    # Nur das eigene Asset → nichts zu tun
    assert (await _post(admin, url, {"asset_ids": [one]})).status_code == 422
    # Unbekanntes Asset → nichts wird angelegt
    missing = await _post(admin, url, {"asset_ids": [two, str(uuid.uuid4())]})
    assert missing.status_code == 404
    async with app.state.session_factory() as db:
        assert await db.scalar(select(func.count()).select_from(AccessRef)) == 1

    copied = await _post(admin, url, {"asset_ids": [two, three, two, one]})
    assert copied.status_code == 200, copied.text
    assert copied.json() == {"created": 2}

    listed = (await reader.get(f"{API}/access-refs", params={"asset_id": three})).json()
    assert listed[0]["name"] == "Admin" and listed[0]["has_password"] is True
    async with app.state.session_factory() as db:
        refs = list((await db.execute(select(AccessRef))).scalars())
        secrets = {r.password_secret_id for r in refs}
        # je Kopie ein eigenes, verschlüsseltes Geheimnis
        assert len(refs) == 3 and len(secrets) == 3 and None not in secrets
        for secret in (await db.execute(select(Secret))).scalars():
            assert b"Kopier-Mich-1!" not in bytes(secret.ciphertext)
        # Das Audit-Log ist append-only und wird zwischen Tests nicht geleert
        event = (
            await db.execute(
                select(AuditEvent).where(
                    AuditEvent.action == "access_ref.copied",
                    AuditEvent.object_id == url.split("/")[-2],
                )
            )
        ).scalar_one()
        assert "Kopier-Mich-1!" not in str(event.details)
        assert event.details["targets"] and event.details["name"] == "Admin"


# ------------------------------------------------------------------ Discovery


async def test_run_all_sources(admin: AsyncClient, reader: AsyncClient, app: FastAPI) -> None:
    store = app.state.secret_store
    async with app.state.session_factory() as db:
        for name, enabled in (("pve-a", True), ("pve-b", True), ("pve-aus", False)):
            secret = await store.create(db, "discovery.token", "x" * 36)
            db.add(
                DiscoverySource(
                    name=name,
                    kind=SourceKind.PVE,
                    base_url=f"https://{name}.lan:8006",
                    token_id="nexora@pve!discovery",
                    token_secret_id=secret.id,
                    tls_mode=TlsMode.SYSTEM_CA,
                    enabled=enabled,
                )
            )
        await db.commit()

    assert (await _post(reader, "/discovery/run-all")).status_code == 403
    first = await _post(admin, "/discovery/run-all")
    assert first.status_code == 202, first.text
    assert len(first.json()["job_ids"]) == 2 and first.json()["skipped"] == 0
    # Bereits eingereihte Abfragen werden übersprungen, nicht doppelt gestartet
    second = (await _post(admin, "/discovery/run-all")).json()
    assert second == {"job_ids": [], "skipped": 2}
    async with app.state.session_factory() as db:
        kinds = list((await db.execute(select(Job.kind))).scalars())
        assert kinds.count("discovery.run") == 2
