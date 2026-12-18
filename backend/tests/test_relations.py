"""„Läuft auf“ und „Verbunden mit“: Prüfungen, Migration der Altdaten, Topologie,
Betriebssystem-Statistik ohne Netzwerkgeräte."""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from nexora.api.app import create_app
from nexora.core.config import Settings
from nexora.db import migrate
from nexora.db.models import Role
from tests.authhelpers import csrf, logged_in, make_user, reset_users
from tests.conftest import make_settings
from tests.test_migrations_and_cli import _fetch

API = "/api/v1"


@pytest.fixture
async def admin(migrated_settings: Settings) -> AsyncIterator[AsyncClient]:
    app: FastAPI = create_app(migrated_settings)
    async with app.router.lifespan_context(app):
        await reset_users(app)
        await make_user(app, "chef", Role.ADMIN)
        client = AsyncClient(
            transport=ASGITransport(app=app, raise_app_exceptions=False),
            base_url="https://testserver",
        )
        await logged_in(client, "chef")
        yield client
        await client.aclose()


async def _asset(admin: AsyncClient, name: str, asset_type: str, **extra: Any) -> str:
    response = await admin.post(
        API + "/assets",
        json={"name": name, "asset_type": asset_type} | extra,
        headers=csrf(admin),
    )
    assert response.status_code == 201, response.text
    return str(response.json()["asset"]["id"])


async def _patch(admin: AsyncClient, asset_id: str, body: dict[str, Any]) -> Any:
    current = (await admin.get(f"{API}/assets/{asset_id}")).json()["asset"]
    return await admin.patch(
        f"{API}/assets/{asset_id}",
        json=body,
        headers=csrf(admin) | {"If-Match": f'"{current["version"]}"'},
    )


async def test_runs_on_and_connected_to(admin: AsyncClient) -> None:
    host = await _asset(admin, "HOST01", "pve_node")
    fw = await _asset(admin, "opnsense", "firewall", parent_id=host)
    guest = await _asset(admin, "cloud01", "lxc", parent_id=host, connected_to_id=fw)

    detail = (await admin.get(f"{API}/assets/{guest}")).json()
    assert detail["parent"]["name"] == "HOST01"
    assert detail["connected_to"]["name"] == "opnsense"
    assert "connected_to_id" in detail["asset"]["locked_fields"]
    fw_detail = (await admin.get(f"{API}/assets/{fw}")).json()
    assert [c["name"] for c in fw_detail["connected"]] == ["cloud01"]
    assert fw_detail["children"] == []

    items = (await admin.get(f"{API}/assets", params={"q": "cloud01"})).json()["items"]
    assert items[0]["parent_name"] == "HOST01"
    assert items[0]["connected_to_name"] == "opnsense"

    # Auf einer Firewall läuft nichts
    response = await _patch(admin, guest, {"parent_id": fw})
    assert response.status_code == 422
    assert "Verbunden mit" in response.text


async def test_relations_reject_cycles_and_self(admin: AsyncClient) -> None:
    switch = await _asset(admin, "Switch", "switch")
    ap = await _asset(admin, "AP01", "access_point", connected_to_id=switch)
    # Kreis über „Verbunden mit“
    assert (await _patch(admin, switch, {"connected_to_id": ap})).status_code == 422
    # auf sich selbst
    assert (await _patch(admin, ap, {"connected_to_id": ap})).status_code == 422
    # Kreis gemischt: VM läuft auf Server, Server hängt hinter der VM
    server = await _asset(admin, "srv", "server")
    vm = await _asset(admin, "vm1", "vm", parent_id=server)
    assert (await _patch(admin, server, {"connected_to_id": vm})).status_code == 422
    # unbekanntes Ziel
    missing = "00000000-0000-0000-0000-000000000001"
    assert (await _patch(admin, vm, {"connected_to_id": missing})).status_code == 422


async def test_topology_tree_uses_connection(admin: AsyncClient) -> None:
    host = await _asset(admin, "HOST01", "pve_node")
    fw = await _asset(admin, "opnsense", "firewall", parent_id=host)
    guest = await _asset(admin, "cloud01", "lxc", parent_id=host, connected_to_id=fw)
    switch = await _asset(admin, "Switch", "switch")
    ap = await _asset(admin, "AP01", "access_point", connected_to_id=switch)

    graph = (await admin.get(f"{API}/topology")).json()
    edges = {(e["source"], e["target"], e["kind"]) for e in graph["edges"]}
    assert (host, fw, "host") in edges
    assert (fw, guest, "host") in edges
    assert (host, guest, "host") not in edges  # nur eine Linie je Gast
    assert (switch, ap, "connected") in edges


async def test_os_counts_skip_network_devices(admin: AsyncClient) -> None:
    await _asset(admin, "Switch", "switch")
    await _asset(admin, "AP01", "access_point")
    await _asset(admin, "Router", "router")
    await _asset(admin, "Drucker", "printer")
    summary = (await admin.get(f"{API}/system/summary")).json()
    assert "Netzwerk-Firmware" not in summary["os_counts"]
    assert summary["os_counts"] == {"Drucker-Firmware": 1}
    items = (await admin.get(f"{API}/assets", params={"asset_type": "switch"})).json()["items"]
    assert items[0]["os"] is None


def test_migration_moves_network_parents(fresh_db: str) -> None:
    settings = make_settings(fresh_db)
    migrate.upgrade(settings, "0011_access_passwords")
    _fetch(
        fresh_db,
        """
        INSERT INTO asset (id, name, asset_type, parent_id, locked_fields) VALUES
          ('00000000-0000-0000-0000-0000000000a1', 'HOST01', 'pve_node', NULL, '{}'),
          ('00000000-0000-0000-0000-0000000000a2', 'opnsense', 'firewall',
           '00000000-0000-0000-0000-0000000000a1', '{}'),
          ('00000000-0000-0000-0000-0000000000a3', 'cloud01', 'lxc',
           '00000000-0000-0000-0000-0000000000a2', '{parent_id,name}'),
          ('00000000-0000-0000-0000-0000000000a4', 'PBS01', 'pbs',
           '00000000-0000-0000-0000-0000000000a1', '{parent_id}'),
          ('00000000-0000-0000-0000-0000000000a5', 'Switch', 'switch', NULL, '{}'),
          ('00000000-0000-0000-0000-0000000000a6', 'AP01', 'access_point',
           '00000000-0000-0000-0000-0000000000a5', '{}')
        """,
    )
    migrate.upgrade(settings)
    rows = {
        r["name"]: r
        for r in _fetch(
            fresh_db,
            "SELECT name, parent_id::text, connected_to_id::text, locked_fields FROM asset",
        )
    }
    a1, a2, a5 = (f"00000000-0000-0000-0000-0000000000a{i}" for i in (1, 2, 5))
    # LXC hinter der Firewall: Anbindung = Firewall, läuft auf deren Host
    assert rows["cloud01"]["connected_to_id"] == a2
    assert rows["cloud01"]["parent_id"] == a1
    assert sorted(rows["cloud01"]["locked_fields"]) == ["connected_to_id", "name"]
    # Host-Zuordnung bleibt
    assert rows["PBS01"]["parent_id"] == a1 and rows["PBS01"]["connected_to_id"] is None
    assert rows["opnsense"]["parent_id"] == a1
    # Gerät unter einem Switch: nur Anbindung, kein Host
    assert rows["AP01"]["connected_to_id"] == a5 and rows["AP01"]["parent_id"] is None
    # Rückweg
    migrate.downgrade(settings, "0011_access_passwords")
    back = {r["name"]: r for r in _fetch(fresh_db, "SELECT name, parent_id::text FROM asset")}
    assert back["AP01"]["parent_id"] == a5
    assert back["cloud01"]["parent_id"] == a1
