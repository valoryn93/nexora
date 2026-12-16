from __future__ import annotations

from datetime import timedelta

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from nexora.api.app import create_app
from nexora.api.cookies import CSRF_COOKIE, SESSION_COOKIE
from nexora.core import clock
from nexora.core.config import Settings
from nexora.db.models import AuditEvent, Role, Secret
from tests.authhelpers import (
    NEW_PASSWORD,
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

ME = "/api/v1/auth/me"
_REAL_UTCNOW = clock.utcnow


@pytest.fixture(autouse=True)
async def _clean(app: FastAPI) -> None:
    await reset_users(app)


def _shift_clock(monkeypatch: pytest.MonkeyPatch, delta: timedelta) -> None:
    """Verschiebt die Zeit der Anwendung relativ zur echten Uhr."""
    monkeypatch.setattr(clock, "utcnow", lambda: _REAL_UTCNOW() + delta)


async def _audit_actions(app: FastAPI, username: str) -> list[str]:
    async with app.state.session_factory() as db:
        rows = await db.execute(
            select(AuditEvent.action).where(AuditEvent.username == username).order_by(AuditEvent.id)
        )
        return list(rows.scalars())


# --------------------------------------------------------------------- Anmeldung


async def test_login_sets_secure_cookies(app: FastAPI, client: AsyncClient) -> None:
    await make_user(app, "anna")
    response = await login(client, "anna")
    assert response.status_code == 200
    assert response.json()["user"]["username"] == "anna"
    cookies = response.headers.get_list("set-cookie")
    session_cookie = next(c for c in cookies if c.startswith(SESSION_COOKIE))
    csrf_cookie = next(c for c in cookies if c.startswith(CSRF_COOKIE))
    for cookie in (session_cookie, csrf_cookie):
        assert "Secure" in cookie
        assert "SameSite=strict" in cookie
        assert "Path=/" in cookie
        assert "Domain" not in cookie
    assert "HttpOnly" in session_cookie
    assert "HttpOnly" not in csrf_cookie
    assert (await client.get(ME)).json()["username"] == "anna"


async def test_username_is_case_insensitive(app: FastAPI, client: AsyncClient) -> None:
    await make_user(app, "anna")
    assert (await login(client, "  ANNA ")).status_code == 200


@pytest.mark.parametrize(
    ("username", "password"),
    [("anna", "falsches-passwort-123"), ("unbekannt", PASSWORD)],
)
async def test_failed_login_is_generic(
    app: FastAPI, client: AsyncClient, username: str, password: str
) -> None:
    await make_user(app, "anna")
    response = await login(client, username, password)
    assert response.status_code == 401
    body = response.json()
    assert body["code"] == "invalid_credentials"
    assert SESSION_COOKIE not in client.cookies
    assert "detail" not in body  # keine Unterscheidung zwischen Fällen


async def test_failed_login_is_audited_and_counted(app: FastAPI, client: AsyncClient) -> None:
    await make_user(app, "anna")
    await login(client, "anna", "falsches-passwort-123")
    assert "auth.login_failed" in await _audit_actions(app, "anna")


async def test_inactive_user_cannot_login(app: FastAPI, client: AsyncClient) -> None:
    await make_user(app, "anna", active=False)
    assert (await login(client, "anna")).status_code == 401


async def test_account_lockout_and_expiry(
    app: FastAPI, client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    await make_user(app, "anna")
    for _ in range(10):
        assert (await login(client, "anna", "falsches-passwort-123")).status_code == 401
    # Gesperrt: auch das richtige Passwort wird abgelehnt.
    assert (await login(client, "anna")).status_code == 401
    assert "auth.account_locked" in await _audit_actions(app, "anna")

    _shift_clock(monkeypatch, timedelta(minutes=16))
    assert (await login(client, "anna")).status_code == 200


async def test_rate_limit_per_ip(migrated_settings: Settings) -> None:
    settings = migrated_settings.model_copy(
        update={"security": migrated_settings.security.model_copy(update={"login_rate_limit": 5})}
    )
    app = create_app(settings)
    async with app.router.lifespan_context(app):
        await reset_users(app)
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="https://t") as ac:
            for _ in range(5):
                assert (await login(ac, "x", "falsches-passwort-1")).status_code == 401
            limited = await login(ac, "x", "falsches-passwort-1")
    assert limited.status_code == 429
    assert int(limited.headers["retry-after"]) > 0


async def test_login_replaces_existing_session(app: FastAPI, client: AsyncClient) -> None:
    await make_user(app, "anna")
    await logged_in(client, "anna")
    first = client.cookies.get(SESSION_COOKIE)
    await logged_in(client, "anna")
    assert client.cookies.get(SESSION_COOKIE) != first
    sessions = (await client.get("/api/v1/auth/sessions")).json()
    assert len(sessions) == 1


async def test_logout(app: FastAPI, client: AsyncClient) -> None:
    await make_user(app, "anna")
    await logged_in(client, "anna")
    response = await client.post("/api/v1/auth/logout")
    assert response.status_code == 204
    assert (await client.get(ME)).status_code == 401
    assert "auth.logout" in await _audit_actions(app, "anna")


async def test_logout_without_session_is_harmless(client: AsyncClient) -> None:
    assert (await client.post("/api/v1/auth/logout")).status_code == 204


async def test_tampered_session_cookie(app: FastAPI, client: AsyncClient) -> None:
    await make_user(app, "anna")
    await logged_in(client, "anna")
    client.cookies.set(SESSION_COOKIE, "manipuliert")
    assert (await client.get(ME)).status_code == 401


# ------------------------------------------------------------- Sitzungsablauf


async def test_idle_timeout(
    app: FastAPI, client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    await make_user(app, "anna")
    await logged_in(client, "anna")
    _shift_clock(monkeypatch, timedelta(minutes=31))
    response = await client.get(ME)
    assert response.status_code == 401


async def test_absolute_timeout(
    app: FastAPI, client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    await make_user(app, "anna")
    await logged_in(client, "anna")
    # Regelmäßige Aktivität verhindert nicht das Ende nach der Höchstdauer.
    for minutes in range(20, 12 * 60, 20):
        _shift_clock(monkeypatch, timedelta(minutes=minutes))
        assert (await client.get(ME)).status_code == 200, minutes
    _shift_clock(monkeypatch, timedelta(hours=12, minutes=1))
    assert (await client.get(ME)).status_code == 401


async def test_deactivating_user_ends_sessions(app: FastAPI, client: AsyncClient) -> None:
    await make_user(app, "admin")
    anna_id = await make_user(app, "anna", Role.READONLY)
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="https://testserver") as anna:
        await logged_in(anna, "anna")
        await logged_in(client, "admin")
        response = await client.patch(
            f"/api/v1/users/{anna_id}",
            json={"is_active": False},
            headers={**csrf(client), "If-Match": '"1"'},
        )
        assert response.status_code == 200, response.text
        assert (await anna.get(ME)).status_code == 401


# ------------------------------------------------------------- CSRF und Herkunft


async def test_csrf_header_required(app: FastAPI, client: AsyncClient) -> None:
    await make_user(app, "anna")
    await logged_in(client, "anna")
    response = await client.post("/api/v1/auth/totp/setup", json={"password": PASSWORD})
    assert response.status_code == 403
    assert response.json()["code"] == "csrf_failed"
    wrong = await client.post(
        "/api/v1/auth/totp/setup",
        json={"password": PASSWORD},
        headers={"X-CSRF-Token": "falsch"},
    )
    assert wrong.json()["code"] == "csrf_failed"


async def test_foreign_origin_rejected(app: FastAPI, client: AsyncClient) -> None:
    await make_user(app, "anna")
    response = await client.post(
        "/api/v1/auth/login",
        json={"username": "anna", "password": PASSWORD},
        headers={"Origin": "https://boese.example"},
    )
    assert response.status_code == 403
    assert response.json()["code"] == "origin_mismatch"
    same = await client.post(
        "/api/v1/auth/login",
        json={"username": "anna", "password": PASSWORD},
        headers={"Origin": "https://testserver"},
    )
    assert same.status_code == 200


async def test_cross_site_fetch_rejected(client: AsyncClient) -> None:
    response = await client.post(
        "/api/v1/auth/login",
        json={"username": "a", "password": "b"},
        headers={"Sec-Fetch-Site": "cross-site"},
    )
    assert response.status_code == 403


async def test_form_post_rejected(client: AsyncClient) -> None:
    response = await client.post(
        "/api/v1/auth/login", data={"username": "anna", "password": PASSWORD}
    )
    assert response.status_code == 415


async def test_oversized_body_rejected(client: AsyncClient) -> None:
    response = await client.post(
        "/api/v1/auth/login",
        content=b"{" + b" " * 1_100_000 + b"}",
        headers={"Content-Type": "application/json"},
    )
    assert response.status_code == 413


async def test_unknown_fields_rejected(app: FastAPI, client: AsyncClient) -> None:
    response = await client.post(
        "/api/v1/auth/login", json={"username": "a", "password": "b", "role": "admin"}
    )
    assert response.status_code == 422


# ------------------------------------------------------------------- Passwort


async def test_must_change_password_flow(app: FastAPI, client: AsyncClient) -> None:
    await make_user(app, "anna", must_change=True)
    response = await login(client, "anna")
    assert response.json()["user"]["must_change_password"] is True

    blocked = await client.get("/api/v1/auth/sessions")
    assert blocked.status_code == 403
    assert blocked.json()["code"] == "password_change_required"
    assert (await client.get(ME)).status_code == 200

    old_cookie = client.cookies.get(SESSION_COOKIE)
    changed = await post(
        client,
        "/api/v1/auth/password",
        {"current_password": PASSWORD, "new_password": NEW_PASSWORD},
    )
    assert changed.status_code == 204
    assert client.cookies.get(SESSION_COOKIE) != old_cookie
    assert (await client.get("/api/v1/auth/sessions")).status_code == 200
    assert (await client.get(ME)).json()["must_change_password"] is False

    await client.post("/api/v1/auth/logout")
    assert (await login(client, "anna")).status_code == 401
    assert (await login(client, "anna", NEW_PASSWORD)).status_code == 200


@pytest.mark.parametrize(
    ("new_password", "fragment"),
    [
        ("kurz", "mindestens 12"),
        ("passwort1234", "verbreitet"),
        ("aaaaaaaabbbb", "zu wenigen"),
        ("anna-ist-toll-2026", "Benutzernamen"),
        (PASSWORD, "unterscheiden"),
    ],
)
async def test_password_policy(
    app: FastAPI, client: AsyncClient, new_password: str, fragment: str
) -> None:
    await make_user(app, "anna")
    await logged_in(client, "anna")
    response = await post(
        client,
        "/api/v1/auth/password",
        {"current_password": PASSWORD, "new_password": new_password},
    )
    assert response.status_code == 422
    assert fragment in response.json()["detail"]


async def test_password_change_needs_current_password(app: FastAPI, client: AsyncClient) -> None:
    await make_user(app, "anna")
    await logged_in(client, "anna")
    response = await post(
        client,
        "/api/v1/auth/password",
        {"current_password": "falsch-falsch-falsch", "new_password": NEW_PASSWORD},
    )
    assert response.status_code == 401
    assert "auth.password_change_failed" in await _audit_actions(app, "anna")


async def test_password_change_ends_other_sessions(app: FastAPI, client: AsyncClient) -> None:
    await make_user(app, "anna")
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="https://testserver") as other:
        await logged_in(other, "anna")
        await logged_in(client, "anna")
        await post(
            client,
            "/api/v1/auth/password",
            {"current_password": PASSWORD, "new_password": NEW_PASSWORD},
        )
        assert (await other.get(ME)).status_code == 401
        assert (await client.get(ME)).status_code == 200


# ----------------------------------------------------------------------- TOTP


async def test_totp_setup_login_and_replay(app: FastAPI, client: AsyncClient) -> None:
    await make_user(app, "anna")
    await logged_in(client, "anna")
    secret, codes = await enable_totp(client)
    assert len(codes) == 10
    assert (await client.get(ME)).json()["totp_enabled"] is True

    await client.post("/api/v1/auth/logout")
    first = await login(client, "anna")
    assert first.json() == {"status": "totp_required", "user": None}
    # Vor dem zweiten Faktor ist nichts zugänglich.
    assert (await client.get(ME)).status_code == 401

    code = totp_code(secret, offset_steps=1)
    done = await post(client, "/api/v1/auth/login/totp", {"code": code})
    assert done.status_code == 200, done.text
    assert (await client.get(ME)).status_code == 200

    # Derselbe Code funktioniert kein zweites Mal.
    await client.post("/api/v1/auth/logout")
    await login(client, "anna")
    replay = await post(client, "/api/v1/auth/login/totp", {"code": code})
    assert replay.status_code == 401


async def test_totp_secret_is_encrypted_at_rest(app: FastAPI, client: AsyncClient) -> None:
    await make_user(app, "anna")
    await logged_in(client, "anna")
    secret, _ = await enable_totp(client)
    async with app.state.session_factory() as db:
        stored = (await db.execute(select(Secret))).scalar_one()
    assert secret.encode() not in stored.ciphertext
    assert stored.purpose == "totp"


async def test_totp_wrong_code_counts_as_failure(app: FastAPI, client: AsyncClient) -> None:
    await make_user(app, "anna")
    await logged_in(client, "anna")
    await enable_totp(client)
    await client.post("/api/v1/auth/logout")
    await login(client, "anna")
    response = await post(client, "/api/v1/auth/login/totp", {"code": "000000"})
    assert response.status_code == 401
    actions = await _audit_actions(app, "anna")
    assert actions[-1] == "auth.login_failed"


async def test_recovery_code_login_once(app: FastAPI, client: AsyncClient) -> None:
    await make_user(app, "anna")
    await logged_in(client, "anna")
    _, codes = await enable_totp(client)
    await client.post("/api/v1/auth/logout")

    await login(client, "anna")
    used = await post(client, "/api/v1/auth/login/totp", {"recovery_code": codes[0].upper()})
    assert used.status_code == 200
    assert used.json()["remaining_recovery_codes"] == 9

    await client.post("/api/v1/auth/logout")
    await login(client, "anna")
    again = await post(client, "/api/v1/auth/login/totp", {"recovery_code": codes[0]})
    assert again.status_code == 401


async def test_mfa_input_requires_exactly_one(app: FastAPI, client: AsyncClient) -> None:
    await make_user(app, "anna")
    await logged_in(client, "anna")
    await enable_totp(client)
    await client.post("/api/v1/auth/logout")
    await login(client, "anna")
    both = await post(
        client, "/api/v1/auth/login/totp", {"code": "123456", "recovery_code": "abcd-efgh-jkmn"}
    )
    assert both.status_code == 422
    none = await post(client, "/api/v1/auth/login/totp", {})
    assert none.status_code == 422


async def test_pending_session_expires(
    app: FastAPI, client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    await make_user(app, "anna")
    await logged_in(client, "anna")
    secret, _ = await enable_totp(client)
    await client.post("/api/v1/auth/logout")
    await login(client, "anna")
    _shift_clock(monkeypatch, timedelta(minutes=6))
    late = await post(client, "/api/v1/auth/login/totp", {"code": totp_code(secret, 1)})
    assert late.status_code == 401


async def test_totp_disable_requires_password_and_code(app: FastAPI, client: AsyncClient) -> None:
    await make_user(app, "anna")
    await logged_in(client, "anna")
    secret, _ = await enable_totp(client)
    bad = await post(
        client,
        "/api/v1/auth/totp/disable",
        {"password": "falsch-falsch-falsch", "code": totp_code(secret, 1)},
    )
    assert bad.status_code == 401
    ok = await post(
        client, "/api/v1/auth/totp/disable", {"password": PASSWORD, "code": totp_code(secret, 1)}
    )
    assert ok.status_code == 204
    assert (await client.get(ME)).json()["totp_enabled"] is False
    async with app.state.session_factory() as db:
        assert (await db.execute(select(Secret))).first() is None


async def test_totp_confirm_with_wrong_code(app: FastAPI, client: AsyncClient) -> None:
    await make_user(app, "anna")
    await logged_in(client, "anna")
    setup = await post(client, "/api/v1/auth/totp/setup", {"password": PASSWORD})
    assert setup.json()["qr_data_uri"].startswith("data:image/svg+xml;base64,")
    assert setup.json()["uri"].startswith("otpauth://totp/Nexora:anna")
    bad = await post(client, "/api/v1/auth/totp/confirm", {"code": "000000"})
    assert bad.status_code == 422
    assert (await client.get(ME)).json()["totp_enabled"] is False


async def test_regenerate_recovery_codes(app: FastAPI, client: AsyncClient) -> None:
    await make_user(app, "anna")
    await logged_in(client, "anna")
    secret, old = await enable_totp(client)
    response = await post(
        client,
        "/api/v1/auth/totp/recovery-codes",
        {"password": PASSWORD, "code": totp_code(secret, 1)},
    )
    assert response.status_code == 200
    new = response.json()["recovery_codes"]
    assert set(new).isdisjoint(old)


# ------------------------------------------------------------------- Sessions


async def test_list_and_revoke_sessions(app: FastAPI, client: AsyncClient) -> None:
    await make_user(app, "anna")
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="https://testserver") as other:
        await logged_in(other, "anna")
        await logged_in(client, "anna")
        sessions = (await client.get("/api/v1/auth/sessions")).json()
        assert len(sessions) == 2
        foreign = next(s for s in sessions if not s["current"])
        response = await client.delete(
            f"/api/v1/auth/sessions/{foreign['id']}", headers=csrf(client)
        )
        assert response.status_code == 204
        assert (await other.get(ME)).status_code == 401


async def test_cannot_revoke_foreign_users_session(app: FastAPI, client: AsyncClient) -> None:
    await make_user(app, "anna")
    await make_user(app, "bert")
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="https://testserver") as bert:
        await logged_in(bert, "bert")
        bert_session = (await bert.get("/api/v1/auth/sessions")).json()[0]["id"]
        await logged_in(client, "anna")
        response = await client.delete(
            f"/api/v1/auth/sessions/{bert_session}", headers=csrf(client)
        )
        assert response.status_code == 404
        assert (await bert.get(ME)).status_code == 200
