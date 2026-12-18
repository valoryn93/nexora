"""Hilfsfunktionen für Tests rund um Anmeldung und Benutzer."""

from __future__ import annotations

import time
import uuid
from typing import Any

import pyotp
from fastapi import FastAPI
from httpx import AsyncClient, Response
from sqlalchemy import text

from nexora.api.cookies import CSRF_COOKIE
from nexora.db.models import Role, User
from nexora.security import passwords

PASSWORD = "Korrekt-Pferd-Batterie-42"
NEW_PASSWORD = "Neues-Langes-Kennwort-2026"


async def reset_users(app: FastAPI) -> None:
    async with app.state.session_factory() as db:
        await db.execute(
            text(
                "TRUNCATE app_user, auth_session, recovery_code, secret, asset, asset_identity, "
                "asset_fact, interface, ip_address, network, job, job_log, worker_heartbeat "
                "CASCADE"
            )
        )
        await db.execute(text("DELETE FROM job_schedule WHERE kind = 'discovery.run'"))
        await db.execute(
            text(
                "TRUNCATE network_client, snmp_profile, topology_edge, access_ref, doc_record, "
                "site CASCADE"
            )
        )
        await db.execute(text("DELETE FROM doc_template WHERE NOT builtin"))
        await db.commit()


async def make_user(
    app: FastAPI,
    username: str,
    role: Role = Role.ADMIN,
    *,
    password: str = PASSWORD,
    must_change: bool = False,
    active: bool = True,
) -> uuid.UUID:
    async with app.state.session_factory() as db:
        user = User(
            username=username,
            display_name=username.title(),
            role=role,
            password_hash=passwords.hash_password(password),
            must_change_password=must_change,
            is_active=active,
        )
        db.add(user)
        await db.commit()
        return user.id


def csrf(client: AsyncClient) -> dict[str, str]:
    token = client.cookies.get(CSRF_COOKIE)
    assert token, "kein CSRF-Cookie vorhanden"
    return {"X-CSRF-Token": token}


async def login(client: AsyncClient, username: str, password: str = PASSWORD) -> Response:
    return await client.post(
        "/api/v1/auth/login", json={"username": username, "password": password}
    )


async def logged_in(client: AsyncClient, username: str, password: str = PASSWORD) -> None:
    response = await login(client, username, password)
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "ok"


async def post(client: AsyncClient, path: str, body: Any = None) -> Response:
    return await client.post(path, json=body, headers=csrf(client))


def totp_code(secret: str, offset_steps: int = 0) -> str:
    return pyotp.TOTP(secret).at(time.time() + 30 * offset_steps)


async def enable_totp(client: AsyncClient, password: str = PASSWORD) -> tuple[str, list[str]]:
    """Richtet TOTP für den angemeldeten Benutzer ein; gibt Secret und Recovery-Codes zurück."""
    setup = await post(client, "/api/v1/auth/totp/setup", {"password": password})
    assert setup.status_code == 200, setup.text
    secret = setup.json()["secret"]
    confirm = await post(client, "/api/v1/auth/totp/confirm", {"code": totp_code(secret)})
    assert confirm.status_code == 200, confirm.text
    return secret, confirm.json()["recovery_codes"]
