from __future__ import annotations

import uuid
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from nexora.db.models import Role
from tests.authhelpers import (
    PASSWORD,
    csrf,
    enable_totp,
    logged_in,
    login,
    make_user,
    post,
    reset_users,
    totp_code,
)


@pytest.fixture(autouse=True)
async def _clean(app: FastAPI) -> None:
    await reset_users(app)


# --------------------------------------------------------------- Rechtematrix
#
# Jeder Endpunkt wird mit drei Identitäten aufgerufen: ohne Anmeldung, als
# Read-only-Benutzer und als Admin. Erwartet wird jeweils der Statuscode der
# Zugriffskontrolle; fachliche Antworten prüfen die übrigen Tests.

ANON, READONLY, ADMIN = "anon", "readonly", "admin"
TARGET = "{target}"
ASSET, IFACE, ADDR, NET, JOB = "{asset}", "{iface}", "{addr}", "{net}", "{job}"

# (Methode, Pfad, Body, erwarteter Status je Identität)
MATRIX: list[tuple[str, str, dict[str, Any] | None, dict[str, int]]] = [
    ("GET", "/api/v1/health", None, {ANON: 200, READONLY: 200, ADMIN: 200}),
    ("GET", "/api/v1/auth/me", None, {ANON: 401, READONLY: 200, ADMIN: 200}),
    ("GET", "/api/v1/auth/sessions", None, {ANON: 401, READONLY: 200, ADMIN: 200}),
    (
        "POST",
        "/api/v1/auth/totp/setup",
        {"password": PASSWORD},
        {ANON: 401, READONLY: 200, ADMIN: 200},
    ),
    ("GET", "/api/v1/users", None, {ANON: 401, READONLY: 403, ADMIN: 200}),
    (
        "POST",
        "/api/v1/users",
        {"username": "neu", "display_name": "Neu", "role": "readonly"},
        {ANON: 401, READONLY: 403, ADMIN: 201},
    ),
    ("GET", f"/api/v1/users/{TARGET}", None, {ANON: 401, READONLY: 403, ADMIN: 200}),
    (
        "PATCH",
        f"/api/v1/users/{TARGET}",
        {"display_name": "Geändert"},
        {ANON: 401, READONLY: 403, ADMIN: 200},
    ),
    (
        "POST",
        f"/api/v1/users/{TARGET}/reset-password",
        None,
        {ANON: 401, READONLY: 403, ADMIN: 200},
    ),
    ("POST", f"/api/v1/users/{TARGET}/reset-totp", None, {ANON: 401, READONLY: 403, ADMIN: 204}),
    ("DELETE", f"/api/v1/users/{TARGET}", None, {ANON: 401, READONLY: 403, ADMIN: 204}),
    ("GET", "/api/v1/audit", None, {ANON: 401, READONLY: 403, ADMIN: 200}),
    ("GET", "/api/v1/system/openapi.json", None, {ANON: 401, READONLY: 403, ADMIN: 200}),
    ("GET", "/api/v1/system/version", None, {ANON: 401, READONLY: 403, ADMIN: 200}),
    ("GET", "/api/v1/system/status", None, {ANON: 401, READONLY: 403, ADMIN: 200}),
    ("GET", "/api/v1/system/summary", None, {ANON: 401, READONLY: 200, ADMIN: 200}),
    # Bestand
    ("GET", "/api/v1/assets", None, {ANON: 401, READONLY: 200, ADMIN: 200}),
    (
        "POST",
        "/api/v1/assets",
        {"name": "neu", "asset_type": "vm"},
        {ANON: 401, READONLY: 403, ADMIN: 201},
    ),
    ("GET", f"/api/v1/assets/{ASSET}", None, {ANON: 401, READONLY: 200, ADMIN: 200}),
    (
        "PATCH",
        f"/api/v1/assets/{ASSET}",
        {"name": "umbenannt"},
        {ANON: 401, READONLY: 403, ADMIN: 200},
    ),
    ("DELETE", f"/api/v1/assets/{ASSET}", None, {ANON: 401, READONLY: 403, ADMIN: 204}),
    ("GET", f"/api/v1/assets/{ASSET}/history", None, {ANON: 401, READONLY: 200, ADMIN: 200}),
    (
        "PUT",
        f"/api/v1/assets/{ASSET}/facts/os",
        {"value": "Debian"},
        {ANON: 401, READONLY: 403, ADMIN: 200},
    ),
    ("DELETE", f"/api/v1/assets/{ASSET}/facts/os", None, {ANON: 401, READONLY: 403, ADMIN: 404}),
    (
        "POST",
        f"/api/v1/assets/{ASSET}/interfaces",
        {"name": "eth9"},
        {ANON: 401, READONLY: 403, ADMIN: 201},
    ),
    ("PATCH", f"/api/v1/interfaces/{IFACE}", {"mtu": 1500}, {ANON: 401, READONLY: 403, ADMIN: 200}),
    ("DELETE", f"/api/v1/interfaces/{IFACE}", None, {ANON: 401, READONLY: 403, ADMIN: 204}),
    (
        "POST",
        f"/api/v1/interfaces/{IFACE}/addresses",
        {"address": "10.9.9.9/24"},
        {ANON: 401, READONLY: 403, ADMIN: 201},
    ),
    ("POST", f"/api/v1/addresses/{ADDR}/primary", None, {ANON: 401, READONLY: 403, ADMIN: 200}),
    ("DELETE", f"/api/v1/addresses/{ADDR}", None, {ANON: 401, READONLY: 403, ADMIN: 204}),
    ("GET", "/api/v1/networks", None, {ANON: 401, READONLY: 200, ADMIN: 200}),
    (
        "POST",
        "/api/v1/networks",
        {"name": "N", "cidr": "10.50.0.0/24"},
        {ANON: 401, READONLY: 403, ADMIN: 201},
    ),
    ("GET", f"/api/v1/networks/{NET}", None, {ANON: 401, READONLY: 200, ADMIN: 200}),
    ("PATCH", f"/api/v1/networks/{NET}", {"name": "Neu"}, {ANON: 401, READONLY: 403, ADMIN: 200}),
    ("DELETE", f"/api/v1/networks/{NET}", None, {ANON: 401, READONLY: 403, ADMIN: 204}),
    # Jobs
    ("GET", "/api/v1/jobs", None, {ANON: 401, READONLY: 200, ADMIN: 200}),
    ("GET", "/api/v1/jobs/kinds", None, {ANON: 401, READONLY: 200, ADMIN: 200}),
    (
        "POST",
        "/api/v1/jobs",
        {"kind": "maintenance.purge_jobs"},
        {ANON: 401, READONLY: 403, ADMIN: 201},
    ),
    ("GET", f"/api/v1/jobs/{JOB}", None, {ANON: 401, READONLY: 200, ADMIN: 200}),
    ("POST", f"/api/v1/jobs/{JOB}/cancel", None, {ANON: 401, READONLY: 403, ADMIN: 200}),
    ("POST", f"/api/v1/jobs/{JOB}/retry", None, {ANON: 401, READONLY: 403, ADMIN: 409}),
]


@pytest.mark.parametrize(("method", "path", "body", "expected"), MATRIX)
@pytest.mark.parametrize("identity", [ANON, READONLY, ADMIN])
async def test_permission_matrix(
    app: FastAPI,
    client: AsyncClient,
    identity: str,
    method: str,
    path: str,
    body: dict[str, Any] | None,
    expected: dict[str, int],
) -> None:
    await make_user(app, "admin")
    await make_user(app, "leser", Role.READONLY)
    target = await make_user(app, "ziel", Role.READONLY)
    if identity != ANON:
        await logged_in(client, "admin" if identity == ADMIN else "leser")

    headers: dict[str, str] = {}
    if method not in {"GET", "HEAD"} and identity != ANON:
        headers.update(csrf(client))
    if method == "PATCH":
        headers["If-Match"] = '"1"'
    ids = await _fixtures(app)
    url = path.replace(TARGET, str(target))
    for placeholder, value in ids.items():
        url = url.replace(placeholder, value)
    response = await client.request(method, url, json=body, headers=headers)
    assert response.status_code == expected[identity], response.text


async def _fixtures(app: FastAPI) -> dict[str, str]:
    """Legt je ein Asset, Interface, Adresse, Netz und Job für die Rechtematrix an."""
    from nexora.db.models import (
        Asset,
        AssetType,
        Interface,
        IpAddress,
        Job,
        Network,
    )

    async with app.state.session_factory() as db:
        asset = Asset(name="matrix", asset_type=AssetType.VM)
        db.add(asset)
        await db.flush()
        iface = Interface(asset_id=asset.id, name="eth0")
        db.add(iface)
        await db.flush()
        addr = IpAddress(interface_id=iface.id, address="10.8.8.8/24")
        net = Network(name="matrix", cidr="10.77.0.0/24")
        job = Job(kind="maintenance.purge_jobs", idempotent=True)
        db.add_all([addr, net, job])
        await db.commit()
        return {
            ASSET: str(asset.id),
            IFACE: str(iface.id),
            ADDR: str(addr.id),
            NET: str(net.id),
            JOB: str(job.id),
        }


# -------------------------------------------------------------- Verwaltung


async def _admin(app: FastAPI, client: AsyncClient) -> uuid.UUID:
    admin_id = await make_user(app, "admin")
    await logged_in(client, "admin")
    return admin_id


async def test_create_user_returns_temporary_password(app: FastAPI, client: AsyncClient) -> None:
    await _admin(app, client)
    response = await post(
        client,
        "/api/v1/users",
        {"username": "Bert", "display_name": " Bert B. ", "role": "readonly"},
    )
    assert response.status_code == 201
    data = response.json()
    assert data["user"]["username"] == "bert"
    assert data["user"]["display_name"] == "Bert B."
    assert data["user"]["must_change_password"] is True
    temp = data["temporary_password"]
    assert len(temp) == 20

    await client.post("/api/v1/auth/logout")
    first = await login(client, "bert", temp)
    assert first.json()["user"]["must_change_password"] is True


async def test_duplicate_username(app: FastAPI, client: AsyncClient) -> None:
    await _admin(app, client)
    body = {"username": "bert", "display_name": "Bert", "role": "readonly"}
    assert (await post(client, "/api/v1/users", body)).status_code == 201
    duplicate = await post(client, "/api/v1/users", body)
    assert duplicate.status_code == 409


@pytest.mark.parametrize("username", ["a", "-bert", "bert berta", "bért", "x" * 64])
async def test_invalid_username(app: FastAPI, client: AsyncClient, username: str) -> None:
    await _admin(app, client)
    response = await post(
        client, "/api/v1/users", {"username": username, "display_name": "X", "role": "readonly"}
    )
    assert response.status_code == 422


async def test_patch_requires_matching_version(app: FastAPI, client: AsyncClient) -> None:
    await _admin(app, client)
    target = await make_user(app, "bert", Role.READONLY)
    url = f"/api/v1/users/{target}"
    missing = await client.patch(url, json={"display_name": "X"}, headers=csrf(client))
    assert missing.status_code == 428

    ok = await client.patch(
        url, json={"display_name": "Bert Neu"}, headers={**csrf(client), "If-Match": '"1"'}
    )
    assert ok.status_code == 200
    assert ok.json()["version"] == 2
    assert ok.headers["etag"] == '"2"'

    stale = await client.patch(
        url, json={"display_name": "Veraltet"}, headers={**csrf(client), "If-Match": '"1"'}
    )
    assert stale.status_code == 412


async def test_admin_can_rename_username(app: FastAPI, client: AsyncClient) -> None:
    admin_id = await make_user(app, "admin", Role.ADMIN)
    await make_user(app, "bert", Role.READONLY)
    await logged_in(client, "admin")
    url = f"/api/v1/users/{admin_id}"

    renamed = await client.patch(
        url, json={"username": " Chef "}, headers={**csrf(client), "If-Match": '"1"'}
    )
    assert renamed.status_code == 200, renamed.text
    assert renamed.json()["username"] == "chef" and renamed.json()["version"] == 2
    # Die laufende Sitzung bleibt gültig; der neue Name steht in /auth/me
    assert (await client.get("/api/v1/auth/me")).json()["username"] == "chef"

    # Vergebener Name und ungültige Namen werden abgelehnt, nichts ändert sich
    taken = await client.patch(
        url, json={"username": "bert"}, headers={**csrf(client), "If-Match": '"2"'}
    )
    assert taken.status_code == 409
    invalid = await client.patch(
        url, json={"username": "-x"}, headers={**csrf(client), "If-Match": '"2"'}
    )
    assert invalid.status_code == 422
    assert (await client.get(url)).json()["username"] == "chef"

    # Anmeldung mit dem alten Namen scheitert, mit dem neuen klappt sie
    await client.post("/api/v1/auth/logout", headers=csrf(client))
    assert (await login(client, "admin", PASSWORD)).status_code == 401
    assert (await login(client, "chef", PASSWORD)).status_code == 200

    # Das Audit-Log hält Alt und Neu fest
    audit = (await client.get("/api/v1/audit", params={"action": "user.updated"})).json()
    assert any(
        e["details"].get("changes", {}).get("username") == {"old": "admin", "new": "chef"}
        for e in audit["items"]
    )


async def test_login_does_not_change_version(app: FastAPI, client: AsyncClient) -> None:
    await _admin(app, client)
    target = await make_user(app, "bert", Role.READONLY)
    from httpx import ASGITransport

    async with AsyncClient(transport=ASGITransport(app=app), base_url="https://testserver") as b:
        await logged_in(b, "bert")
    response = await client.get(f"/api/v1/users/{target}")
    assert response.json()["version"] == 1


async def test_last_admin_is_protected(app: FastAPI, client: AsyncClient) -> None:
    admin_id = await _admin(app, client)
    headers = {**csrf(client), "If-Match": '"1"'}
    demote = await client.patch(
        f"/api/v1/users/{admin_id}", json={"role": "readonly"}, headers=headers
    )
    assert demote.status_code == 409
    deactivate = await client.patch(
        f"/api/v1/users/{admin_id}", json={"is_active": False}, headers=headers
    )
    assert deactivate.status_code == 409
    delete_self = await client.delete(f"/api/v1/users/{admin_id}", headers=csrf(client))
    assert delete_self.status_code == 409


async def test_second_admin_can_be_demoted(app: FastAPI, client: AsyncClient) -> None:
    await _admin(app, client)
    other = await make_user(app, "zweit")
    response = await client.patch(
        f"/api/v1/users/{other}",
        json={"role": "readonly"},
        headers={**csrf(client), "If-Match": '"1"'},
    )
    assert response.status_code == 200
    assert response.json()["role"] == "readonly"


async def test_reset_password_unlocks_and_ends_sessions(app: FastAPI, client: AsyncClient) -> None:
    await _admin(app, client)
    target = await make_user(app, "bert", Role.READONLY)
    from httpx import ASGITransport

    async with AsyncClient(transport=ASGITransport(app=app), base_url="https://testserver") as b:
        await logged_in(b, "bert")
        for _ in range(10):
            await login(client, "bert", "falsches-passwort-1")
        await logged_in(client, "admin")
        detail = (await client.get(f"/api/v1/users/{target}")).json()
        assert detail["locked"] is True

        reset = await post(client, f"/api/v1/users/{target}/reset-password")
        temp = reset.json()["temporary_password"]
        assert (await b.get("/api/v1/auth/me")).status_code == 401
        assert (await client.get(f"/api/v1/users/{target}")).json()["locked"] is False
        assert (await login(b, "bert", temp)).status_code == 200


async def test_admin_resets_totp(app: FastAPI, client: AsyncClient) -> None:
    await _admin(app, client)
    target = await make_user(app, "bert", Role.READONLY)
    from httpx import ASGITransport

    async with AsyncClient(transport=ASGITransport(app=app), base_url="https://testserver") as b:
        await logged_in(b, "bert")
        await enable_totp(b)
        response = await post(client, f"/api/v1/users/{target}/reset-totp")
        assert response.status_code == 204
        assert (await b.get("/api/v1/auth/me")).status_code == 401
        relogin = await login(b, "bert")
        assert relogin.json()["status"] == "ok"


async def test_delete_user(app: FastAPI, client: AsyncClient) -> None:
    await _admin(app, client)
    target = await make_user(app, "bert", Role.READONLY)
    assert (await client.delete(f"/api/v1/users/{target}", headers=csrf(client))).status_code == 204
    assert (await client.get(f"/api/v1/users/{target}")).status_code == 404


async def test_readonly_cannot_escalate(app: FastAPI, client: AsyncClient) -> None:
    leser = await make_user(app, "leser", Role.READONLY)
    await logged_in(client, "leser")
    response = await client.patch(
        f"/api/v1/users/{leser}",
        json={"role": "admin"},
        headers={**csrf(client), "If-Match": '"1"'},
    )
    assert response.status_code == 403
    assert (await client.get("/api/v1/auth/me")).json()["role"] == "readonly"


# -------------------------------------------------------------------- Audit


async def test_audit_log_pagination_and_filter(app: FastAPI, client: AsyncClient) -> None:
    await _admin(app, client)
    for i in range(3):
        await post(
            client,
            "/api/v1/users",
            {"username": f"nutzer{i}", "display_name": f"N{i}", "role": "readonly"},
        )
    page = (await client.get("/api/v1/audit", params={"limit": 2, "action": "user.created"})).json()
    assert len(page["items"]) == 2
    assert all(item["action"] == "user.created" for item in page["items"])
    assert page["next_cursor"] is not None
    rest = (
        await client.get(
            "/api/v1/audit",
            params={"limit": 2, "action": "user.created", "before_id": page["next_cursor"]},
        )
    ).json()
    ids = [i["id"] for i in page["items"]] + [i["id"] for i in rest["items"]]
    assert ids == sorted(ids, reverse=True)
    assert len(set(ids)) == len(ids)


async def test_audit_never_contains_secrets(app: FastAPI, client: AsyncClient) -> None:
    await _admin(app, client)
    secret, codes = await enable_totp(client)
    await post(
        client,
        "/api/v1/auth/password",
        {"current_password": PASSWORD, "new_password": "Ganz-Neues-Passwort-77"},
    )
    created = await post(
        client, "/api/v1/users", {"username": "carla", "display_name": "C", "role": "readonly"}
    )
    temp = created.json()["temporary_password"]
    page = await client.get("/api/v1/audit", params={"limit": 200})
    text = page.text
    for forbidden in (
        PASSWORD,
        "Ganz-Neues-Passwort-77",
        secret,
        temp,
        codes[0],
        totp_code(secret),
    ):
        assert forbidden not in text


async def test_audit_rejects_invalid_filters(app: FastAPI, client: AsyncClient) -> None:
    await _admin(app, client)
    for params in (
        {"limit": 0},
        {"limit": 500},
        {"action": "'; DROP TABLE x"},
        {"user_id": "kein-uuid"},
        {"unbekannt": "1"},
    ):
        response = await client.get("/api/v1/audit", params=params)
        assert response.status_code == 422, params


async def test_concurrent_demotion_keeps_one_admin(app: FastAPI) -> None:
    """Zwei Admins stufen sich gleichzeitig gegenseitig herab: einer muss bleiben."""
    import asyncio

    from httpx import ASGITransport
    from sqlalchemy import func, select

    from nexora.db.models import User

    a_id = await make_user(app, "admin-a")
    b_id = await make_user(app, "admin-b")
    transport = ASGITransport(app=app)
    async with (
        AsyncClient(transport=transport, base_url="https://testserver") as a,
        AsyncClient(transport=transport, base_url="https://testserver") as b,
    ):
        await logged_in(a, "admin-a")
        await logged_in(b, "admin-b")
        results = await asyncio.gather(
            a.patch(
                f"/api/v1/users/{b_id}",
                json={"role": "readonly"},
                headers={**csrf(a), "If-Match": '"1"'},
            ),
            b.patch(
                f"/api/v1/users/{a_id}",
                json={"role": "readonly"},
                headers={**csrf(b), "If-Match": '"1"'},
            ),
        )
    # Je nach Reihenfolge scheitert die zweite Änderung an der Admin-Prüfung (409)
    # oder daran, dass ihr Absender schon kein Admin mehr ist (403).
    codes = sorted(r.status_code for r in results)
    assert codes[0] == 200
    assert codes[1] in {403, 409}
    async with app.state.session_factory() as db:
        admins = await db.execute(
            select(func.count()).select_from(User).where(User.role == Role.ADMIN)
        )
        assert admins.scalar_one() == 1
