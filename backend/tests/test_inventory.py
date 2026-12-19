from __future__ import annotations

from typing import Any

import asyncpg
import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from nexora.db.models import Role
from tests.authhelpers import csrf, logged_in, make_user, reset_users


@pytest.fixture(autouse=True)
async def _admin(app: FastAPI, client: AsyncClient) -> None:
    await reset_users(app)
    await make_user(app, "admin")
    await logged_in(client, "admin")


async def _post(client: AsyncClient, path: str, body: dict[str, Any] | None = None) -> Any:
    return await client.post(f"/api/v1{path}", json=body, headers=csrf(client))


async def _patch(client: AsyncClient, path: str, body: dict[str, Any], version: int) -> Any:
    return await client.patch(
        f"/api/v1{path}", json=body, headers={**csrf(client), "If-Match": f'"{version}"'}
    )


async def _asset(client: AsyncClient, **fields: Any) -> dict[str, Any]:
    body = {"name": "pve01", "asset_type": "pve_node", **fields}
    response = await _post(client, "/assets", body)
    assert response.status_code == 201, response.text
    result: dict[str, Any] = response.json()["asset"]
    return result


async def _interface(client: AsyncClient, asset_id: str, **fields: Any) -> dict[str, Any]:
    response = await _post(client, f"/assets/{asset_id}/interfaces", {"name": "eth0", **fields})
    assert response.status_code == 201, response.text
    result: dict[str, Any] = response.json()
    return result


# ---------------------------------------------------------------------- Assets


async def test_create_and_read_asset(client: AsyncClient) -> None:
    asset = await _asset(
        client,
        hostname="PVE01.Home.Lan.",
        location=" Keller ",
        tags=["Proxmox", "kern", "kern"],
        serial_number="ABC123",
    )
    assert asset["hostname"] == "pve01.home.lan"
    assert asset["location"] == "Keller"
    assert asset["tags"] == ["kern", "proxmox"]
    assert asset["status"] == "active"
    assert asset["source"] == "manual"
    assert set(asset["locked_fields"]) >= {"name", "hostname", "serial_number"}

    detail = (await client.get(f"/api/v1/assets/{asset['id']}")).json()
    assert detail["asset"]["id"] == asset["id"]
    assert detail["interfaces"] == [] and detail["children"] == []


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("hostname", "nicht gültig!"),
        ("hostname", "-start.lan"),
        ("tags", ["mit leerzeichen"]),
        ("tags", [f"t{i}" for i in range(21)]),
        ("asset_type", "toaster"),
        ("name", ""),
        ("name", "x" * 101),
    ],
)
async def test_asset_validation(client: AsyncClient, field: str, value: Any) -> None:
    response = await _post(client, "/assets", {"name": "a", "asset_type": "vm", field: value})
    assert response.status_code == 422


async def test_parent_hierarchy_and_cycles(client: AsyncClient) -> None:
    host = await _asset(client, name="pve01")
    guest = await _asset(client, name="dns01", asset_type="lxc", parent_id=host["id"])
    detail = (await client.get(f"/api/v1/assets/{host['id']}")).json()
    assert [c["name"] for c in detail["children"]] == ["dns01"]

    # Host unter seinen eigenen Gast hängen → Kreis
    cycle = await _patch(client, f"/assets/{host['id']}", {"parent_id": guest["id"]}, 1)
    assert cycle.status_code == 422
    self_parent = await _patch(client, f"/assets/{host['id']}", {"parent_id": host["id"]}, 1)
    assert self_parent.status_code == 422
    missing = await _post(
        client,
        "/assets",
        {"name": "x", "asset_type": "vm", "parent_id": "00000000-0000-0000-0000-000000000001"},
    )
    assert missing.status_code == 422

    # Löschen des Hosts lässt den Gast bestehen (ohne Zuordnung)
    assert (
        await client.delete(f"/api/v1/assets/{host['id']}", headers=csrf(client))
    ).status_code == 204
    orphan = (await client.get(f"/api/v1/assets/{guest['id']}")).json()
    assert orphan["asset"]["parent_id"] is None


async def test_update_versioning_and_locked_fields(client: AsyncClient) -> None:
    asset = await _asset(client)
    ok = await _patch(client, f"/assets/{asset['id']}", {"description": "Hauptserver"}, 1)
    assert ok.status_code == 200
    data = ok.json()["asset"]
    assert data["version"] == 2
    assert "description" in data["locked_fields"]
    assert ok.headers["etag"] == '"2"'

    stale = await _patch(client, f"/assets/{asset['id']}", {"description": "alt"}, 1)
    assert stale.status_code == 412
    unchanged = await _patch(client, f"/assets/{asset['id']}", {"description": "Hauptserver"}, 2)
    assert unchanged.json()["asset"]["version"] == 2
    null_name = await _patch(client, f"/assets/{asset['id']}", {"name": None}, 2)
    assert null_name.status_code == 422
    cleared = await _patch(client, f"/assets/{asset['id']}", {"description": None}, 2)
    assert cleared.json()["asset"]["description"] is None


async def test_identity_conflicts(client: AsyncClient) -> None:
    a = await _asset(client, name="a", serial_number="SN-1", hostname="a.lan")
    b = await _asset(client, name="b", asset_type="vm")
    dup_serial = await _patch(client, f"/assets/{b['id']}", {"serial_number": "sn-1"}, 1)
    assert dup_serial.status_code == 409
    assert "a" in dup_serial.json()["detail"]
    dup_host = await _patch(client, f"/assets/{b['id']}", {"hostname": "A.lan"}, 1)
    assert dup_host.status_code == 409

    await _interface(client, a["id"], mac="BC-24-11-AA-BB-CC")
    dup_mac = await _post(
        client, f"/assets/{b['id']}/interfaces", {"name": "eth0", "mac": "bc24.11aa.bbcc"}
    )
    assert dup_mac.status_code == 409

    # Nach Änderung am ersten Asset ist der Wert wieder frei.
    await _patch(client, f"/assets/{a['id']}", {"serial_number": "SN-2"}, 1)
    assert (
        await _patch(client, f"/assets/{b['id']}", {"serial_number": "SN-1"}, 1)
    ).status_code == 200


async def test_search_filter_and_pagination(client: AsyncClient) -> None:
    host = await _asset(client, name="pve01")
    for i in range(5):
        await _asset(
            client,
            name=f"lxc-{i}",
            asset_type="lxc",
            parent_id=host["id"],
            tags=["dienst"] if i % 2 else [],
        )
    vm = await _asset(client, name="vaultwarden", asset_type="vm", status="inactive")
    iface = await _interface(client, vm["id"], mac="02:00:00:00:00:99")
    await _post(client, f"/interfaces/{iface['id']}/addresses", {"address": "192.168.10.77/24"})

    async def names(**params: Any) -> list[str]:
        response = await client.get("/api/v1/assets", params=params)
        assert response.status_code == 200, response.text
        return [a["name"] for a in response.json()["items"]]

    assert await names(asset_type="lxc") == [f"lxc-{i}" for i in range(5)]
    assert await names(status="inactive") == ["vaultwarden"]
    assert await names(q="192.168.10.77") == ["vaultwarden"]
    assert await names(q="00:99") == ["vaultwarden"]
    assert await names(q="VAULT") == ["vaultwarden"]
    assert await names(q="100%_") == []  # Platzhalter werden nicht interpretiert
    assert await names(tag="dienst") == ["lxc-1", "lxc-3"]
    assert await names(parent_id=host["id"]) == [f"lxc-{i}" for i in range(5)]

    collected: list[str] = []
    cursor = None
    while True:
        params: dict[str, Any] = {"limit": 3}
        if cursor:
            params["cursor"] = cursor
        page = (await client.get("/api/v1/assets", params=params)).json()
        collected += [a["name"] for a in page["items"]]
        cursor = page["next_cursor"]
        if not cursor:
            break
    assert collected == sorted(collected) and len(collected) == 7
    bad = await client.get("/api/v1/assets", params={"cursor": "kaputt!!"})
    assert bad.status_code == 422


async def test_facts(client: AsyncClient) -> None:
    asset = await _asset(client)
    url = f"/api/v1/assets/{asset['id']}/facts/os.version"
    ok = await client.put(
        url, json={"value": {"name": "Debian", "version": "13"}}, headers=csrf(client)
    )
    assert ok.status_code == 200
    assert ok.json()["source"] == "manual"
    bad_key = await client.put(
        f"/api/v1/assets/{asset['id']}/facts/Ungültig", json={"value": 1}, headers=csrf(client)
    )
    assert bad_key.status_code == 422
    too_big = await client.put(url, json={"value": "x" * 20_000}, headers=csrf(client))
    assert too_big.status_code == 422
    facts = (await client.get(f"/api/v1/assets/{asset['id']}")).json()["facts"]
    assert facts[0]["value"]["version"] == "13"
    assert (await client.delete(url, headers=csrf(client))).status_code == 204
    assert (await client.delete(url, headers=csrf(client))).status_code == 404


# ------------------------------------------------- Schnittstellen und Netze


async def test_interfaces_addresses_and_networks(client: AsyncClient) -> None:
    asset = await _asset(client)
    iface = await _interface(
        client, asset["id"], name="vmbr0", mac="BC:24:11:00:00:01", vlan_ids=[30, 10, 10], mtu=1500
    )
    assert iface["vlan_ids"] == [10, 30]
    assert iface["mac"] == "bc:24:11:00:00:01"
    dup = await _post(client, f"/assets/{asset['id']}/interfaces", {"name": "vmbr0"})
    assert dup.status_code == 409

    addr = await _post(
        client,
        f"/interfaces/{iface['id']}/addresses",
        {"address": "192.168.10.2/24", "is_primary": True},
    )
    assert addr.status_code == 201
    assert addr.json()["network_id"] is None

    # Netz anlegen → Adresse wird zugeordnet
    net = await _post(
        client,
        "/networks",
        {"name": "Server", "vlan_id": 10, "cidr": "192.168.10.0/24", "gateway": "192.168.10.1"},
    )
    assert net.status_code == 201
    network = net.json()
    assert network["address_count"] == 1
    assert network["capacity"] == 254
    detail = (await client.get(f"/api/v1/networks/{network['id']}")).json()
    assert detail["addresses"][0]["asset"]["name"] == "pve01"

    # Spezifischeres Netz gewinnt
    small = (await _post(client, "/networks", {"name": "Klein", "cidr": "192.168.10.0/28"})).json()
    asset_detail = (await client.get(f"/api/v1/assets/{asset['id']}")).json()
    assert asset_detail["addresses"][0]["network_id"] == small["id"]
    await client.delete(f"/api/v1/networks/{small['id']}", headers=csrf(client))
    asset_detail = (await client.get(f"/api/v1/assets/{asset['id']}")).json()
    assert asset_detail["addresses"][0]["network_id"] == network["id"]

    # Nur eine primäre Adresse je Asset
    second = (
        await _post(
            client,
            f"/interfaces/{iface['id']}/addresses",
            {"address": "10.0.0.5/8", "is_primary": True},
        )
    ).json()
    addresses = (await client.get(f"/api/v1/assets/{asset['id']}")).json()["addresses"]
    assert [a["address"] for a in addresses if a["is_primary"]] == ["10.0.0.5/8"]
    other = next(a for a in addresses if a["id"] != second["id"])
    await _post(client, f"/addresses/{other['id']}/primary")
    addresses = (await client.get(f"/api/v1/assets/{asset['id']}")).json()["addresses"]
    assert [a["address"] for a in addresses if a["is_primary"]] == ["192.168.10.2/24"]

    # Interface ändern und löschen
    upd = await client.patch(
        f"/api/v1/interfaces/{iface['id']}", json={"mtu": 9000}, headers=csrf(client)
    )
    assert upd.json()["mtu"] == 9000
    assert (
        await client.delete(f"/api/v1/interfaces/{iface['id']}", headers=csrf(client))
    ).status_code == 204
    assert (await client.get(f"/api/v1/assets/{asset['id']}")).json()["addresses"] == []


async def test_ip_conflict_is_reported(client: AsyncClient) -> None:
    a = await _asset(client, name="a")
    b = await _asset(client, name="b", asset_type="vm")
    ia = await _interface(client, a["id"])
    ib = await _interface(client, b["id"])
    await _post(client, f"/interfaces/{ia['id']}/addresses", {"address": "192.168.10.9/24"})
    response = await _post(client, f"/interfaces/{ib['id']}/addresses", {"address": "192.168.10.9"})
    assert response.status_code == 201
    assert response.json()["conflicts"] == ["a"]


@pytest.mark.parametrize("address", ["kein-ip", "0.0.0.0", "224.0.0.1", "192.168.1.300"])  # noqa: S104
async def test_invalid_addresses(client: AsyncClient, address: str) -> None:
    asset = await _asset(client)
    iface = await _interface(client, asset["id"])
    response = await _post(client, f"/interfaces/{iface['id']}/addresses", {"address": address})
    assert response.status_code == 422


@pytest.mark.parametrize(
    ("body", "fragment"),
    [
        ({"cidr": "192.168.10.5/24"}, "192.168.10.0/24"),
        ({"cidr": "abc"}, "kein gültiges Netz"),
        ({"cidr": "192.168.10.0/24", "gateway": "10.0.0.1"}, "nicht im Netz"),
        ({"cidr": "192.168.10.0/24", "vlan_id": 5000}, None),
    ],
)
async def test_network_validation(
    client: AsyncClient, body: dict[str, Any], fragment: str | None
) -> None:
    response = await _post(client, "/networks", {"name": "N", **body})
    assert response.status_code == 422
    if fragment:
        assert fragment in response.json()["detail"]


async def test_network_update_and_duplicates(client: AsyncClient) -> None:
    net = (await _post(client, "/networks", {"name": "IoT", "cidr": "192.168.40.0/24"})).json()
    dup = await _post(client, "/networks", {"name": "Doppelt", "cidr": "192.168.40.0/24"})
    assert dup.status_code == 409
    upd = await _patch(
        client, f"/networks/{net['id']}", {"vlan_id": 40, "gateway": "192.168.40.1"}, 1
    )
    assert upd.status_code == 200 and upd.json()["vlan_id"] == 40
    bad_gw = await _patch(client, f"/networks/{net['id']}", {"cidr": "10.40.0.0/16"}, 2)
    assert bad_gw.status_code == 422  # Gateway läge außerhalb
    ipv6 = await _post(client, "/networks", {"name": "v6", "cidr": "fd00:10::/64"})
    assert ipv6.status_code == 201


# -------------------------------------------------------------------- Historie


async def test_history_records_changes_and_survives_delete(
    client: AsyncClient, database_dsn: str
) -> None:
    asset = await _asset(client)
    await _patch(client, f"/assets/{asset['id']}", {"location": "Keller", "status": "inactive"}, 1)
    iface = await _interface(client, asset["id"])
    await _post(client, f"/interfaces/{iface['id']}/addresses", {"address": "192.168.10.3/24"})
    await client.delete(f"/api/v1/assets/{asset['id']}", headers=csrf(client))

    history = (await client.get(f"/api/v1/assets/{asset['id']}/history")).json()
    actions = [(h["object_type"], h["action"]) for h in history]
    assert actions[0] == ("asset", "deleted")
    assert ("asset", "updated") in actions and ("ip_address", "created") in actions
    update = next(h for h in history if h["action"] == "updated" and h["object_type"] == "asset")
    assert update["changes"]["status"] == {"old": "active", "new": "inactive"}
    assert update["username"] == "admin"

    conn = await asyncpg.connect(database_dsn)
    try:
        with pytest.raises(asyncpg.InsufficientPrivilegeError):
            await conn.execute("DELETE FROM change_event")
    finally:
        await conn.close()


async def test_readonly_can_read_but_not_write(app: FastAPI, client: AsyncClient) -> None:
    asset = await _asset(client)
    await make_user(app, "leser", Role.READONLY)
    await client.post("/api/v1/auth/logout")
    await logged_in(client, "leser")
    assert (await client.get(f"/api/v1/assets/{asset['id']}")).status_code == 200
    assert (await client.get("/api/v1/networks")).status_code == 200
    denied = await _patch(client, f"/assets/{asset['id']}", {"name": "x"}, 1)
    assert denied.status_code == 403


# ------------------------------------------------------------ Sammeländerung


async def test_bulk_update_connected_to_site_and_role(client: AsyncClient) -> None:
    switch = await _asset(client, name="switch01", asset_type="switch")
    a = await _asset(client, name="dns01", asset_type="lxc")
    b = await _asset(client, name="web01", asset_type="lxc")
    site = (await _post(client, "/sites", {"name": "Tatern"})).json()

    response = await _post(
        client,
        "/assets/bulk-update",
        {
            "ids": [a["id"], b["id"], switch["id"]],
            "changes": {"connected_to_id": switch["id"], "site_id": site["id"]},
        },
    )
    assert response.status_code == 200, response.text
    # Der Switch selbst bleibt unverändert beim Ziel „sich selbst“, bekommt aber den Standort.
    assert response.json() == {"updated": 3, "unchanged": 0}
    for asset_id, connected in ((a["id"], True), (b["id"], True), (switch["id"], False)):
        detail = (await client.get(f"/api/v1/assets/{asset_id}")).json()
        assert detail["asset"]["site_id"] == site["id"]
        assert (detail["asset"]["connected_to_id"] == switch["id"]) is connected
        assert detail["asset"]["version"] == 2

    # Zweiter Lauf mit denselben Werten ändert nichts und erhöht keine Version.
    again = await _post(
        client,
        "/assets/bulk-update",
        {"ids": [a["id"], b["id"]], "changes": {"connected_to_id": switch["id"]}},
    )
    assert again.json() == {"updated": 0, "unchanged": 2}

    # null leert das Feld; Funktion wird für alle gesetzt.
    cleared = await _post(
        client,
        "/assets/bulk-update",
        {"ids": [a["id"], b["id"]], "changes": {"connected_to_id": None, "role": "Webdienst"}},
    )
    assert cleared.json() == {"updated": 2, "unchanged": 0}
    detail = (await client.get(f"/api/v1/assets/{a['id']}")).json()
    assert detail["asset"]["connected_to_id"] is None
    assert detail["asset"]["role"] == "Webdienst"
    history = (await client.get(f"/api/v1/assets/{a['id']}/history")).json()
    assert [e["action"] for e in history].count("updated") == 2


async def test_bulk_update_is_all_or_nothing(client: AsyncClient) -> None:
    host = await _asset(client, name="pve01", asset_type="pve_node")
    printer = await _asset(client, name="drucker", asset_type="printer")
    ok = await _asset(client, name="aaa-ok", asset_type="lxc")
    bad = await _asset(client, name="zzz-bad", asset_type="lxc")
    # Auf einem Drucker kann nichts „laufen“: das Ziel ist für alle ungültig.
    response = await _post(
        client,
        "/assets/bulk-update",
        {"ids": [ok["id"], bad["id"]], "changes": {"parent_id": printer["id"]}},
    )
    assert response.status_code == 422
    assert "aaa-ok" in response.json()["detail"]
    for asset in (ok, bad):
        detail = (await client.get(f"/api/v1/assets/{asset['id']}")).json()
        assert detail["asset"]["parent_id"] is None and detail["asset"]["version"] == 1

    # Ein Kreis bei nur einem der Assets rollt auch die übrigen zurück.
    await _patch(client, f"/assets/{host['id']}", {"connected_to_id": bad["id"]}, 1)
    response = await _post(
        client,
        "/assets/bulk-update",
        {"ids": [ok["id"], bad["id"]], "changes": {"connected_to_id": host["id"]}},
    )
    assert response.status_code == 422
    detail = (await client.get(f"/api/v1/assets/{ok['id']}")).json()
    assert detail["asset"]["connected_to_id"] is None


async def test_bulk_update_validation_and_permissions(app: FastAPI, client: AsyncClient) -> None:
    asset = await _asset(client, name="dns01", asset_type="lxc")
    missing = "00000000-0000-4000-8000-000000000001"
    for body in (
        {"ids": [], "changes": {"role": "x"}},
        {"ids": [asset["id"], asset["id"]], "changes": {"role": "x"}},
        {"ids": [asset["id"]], "changes": {}},
        {"ids": [asset["id"]], "changes": {"name": "neu"}},
        {"ids": ["kein-uuid"], "changes": {"role": "x"}},
    ):
        assert (await _post(client, "/assets/bulk-update", body)).status_code == 422, body
    gone = await _post(client, "/assets/bulk-update", {"ids": [missing], "changes": {"role": "x"}})
    assert gone.status_code == 404
    unknown_site = await _post(
        client,
        "/assets/bulk-update",
        {"ids": [asset["id"]], "changes": {"site_id": missing}},
    )
    assert unknown_site.status_code == 404  # wie bei der Einzeländerung
    # Ohne CSRF-Header abgelehnt
    assert (
        await client.post(
            "/api/v1/assets/bulk-update", json={"ids": [asset["id"]], "changes": {"role": "x"}}
        )
    ).status_code == 403

    await make_user(app, "leser", role=Role.READONLY)
    await logged_in(client, "leser")
    denied = await _post(
        client, "/assets/bulk-update", {"ids": [asset["id"]], "changes": {"role": "x"}}
    )
    assert denied.status_code == 403


async def test_bulk_update_networks(client: AsyncClient) -> None:
    site = (await _post(client, "/sites", {"name": "Tatern"})).json()
    n1 = (await _post(client, "/networks", {"name": "Server", "cidr": "192.168.10.0/24"})).json()
    n2 = (await _post(client, "/networks", {"name": "IoT", "cidr": "192.168.20.0/24"})).json()
    response = await _post(
        client,
        "/networks/bulk-update",
        {
            "ids": [n1["id"], n2["id"]],
            "changes": {"site_id": site["id"], "dns_suffix": "tatern.lan", "kind": "server"},
        },
    )
    assert response.status_code == 200, response.text
    assert response.json() == {"updated": 2, "unchanged": 0}
    for network in (n1, n2):
        detail = (await client.get(f"/api/v1/networks/{network['id']}")).json()["network"]
        assert detail["site_id"] == site["id"] and detail["dns_suffix"] == "tatern.lan"
        assert detail["kind"] == "server" and detail["version"] == 2

    again = await _post(
        client, "/networks/bulk-update", {"ids": [n1["id"]], "changes": {"kind": "server"}}
    )
    assert again.json() == {"updated": 0, "unchanged": 1}
    cleared = await _post(
        client,
        "/networks/bulk-update",
        {"ids": [n1["id"], n2["id"]], "changes": {"site_id": None, "dns_suffix": None}},
    )
    assert cleared.json() == {"updated": 2, "unchanged": 0}
    detail = (await client.get(f"/api/v1/networks/{n1['id']}")).json()["network"]
    assert detail["site_id"] is None and detail["dns_suffix"] is None


async def test_bulk_update_networks_is_all_or_nothing_and_validated(client: AsyncClient) -> None:
    n1 = (await _post(client, "/networks", {"name": "Server", "cidr": "192.168.10.0/24"})).json()
    n2 = (await _post(client, "/networks", {"name": "IoT", "cidr": "192.168.20.0/24"})).json()
    missing = "00000000-0000-4000-8000-000000000001"
    # Ungültiger Standort: nichts wird geändert
    bad = await _post(
        client,
        "/networks/bulk-update",
        {"ids": [n1["id"], n2["id"]], "changes": {"kind": "iot", "site_id": missing}},
    )
    assert bad.status_code == 404
    for network in (n1, n2):
        detail = (await client.get(f"/api/v1/networks/{network['id']}")).json()["network"]
        assert detail["kind"] is None and detail["version"] == 1
    for body in (
        {"ids": [], "changes": {"kind": "iot"}},
        {"ids": [n1["id"], n1["id"]], "changes": {"kind": "iot"}},
        {"ids": [n1["id"]], "changes": {}},
        {"ids": [n1["id"]], "changes": {"kind": "gibtsnicht"}},
        {"ids": [n1["id"]], "changes": {"cidr": "10.0.0.0/8"}},
    ):
        assert (await _post(client, "/networks/bulk-update", body)).status_code == 422, body
    gone = await _post(
        client, "/networks/bulk-update", {"ids": [missing], "changes": {"kind": "iot"}}
    )
    assert gone.status_code == 404
