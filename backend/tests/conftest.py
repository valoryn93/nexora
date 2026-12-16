"""Gemeinsame Fixtures.

Die Datenbanktests laufen gegen ein echtes PostgreSQL. Die Verbindung zu einem
Konto mit CREATEDB-Recht kommt aus ``NEXORA_TEST_ADMIN_DSN`` (asyncpg-Format,
z. B. ``postgresql://nexora_test:nexora_test@127.0.0.1:5432/postgres``). Pro
Testlauf wird eine frische Datenbank angelegt und danach gelöscht.
"""

from __future__ import annotations

import asyncio
import os
import secrets
import tempfile
from collections.abc import AsyncIterator, Iterator
from pathlib import Path

import asyncpg
import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from nexora.api.app import create_app
from nexora.core.config import Settings
from nexora.db import migrate
from nexora.security.secretbox import generate_master_key

ADMIN_DSN = os.environ.get(
    "NEXORA_TEST_ADMIN_DSN", "postgresql://nexora_test:nexora_test@127.0.0.1:5432/postgres"
)


@pytest.fixture(autouse=True)
def _isolated_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Keine Einstellungen aus der Umgebung oder /etc/nexora in Tests übernehmen."""
    for key in list(os.environ):
        if key.startswith("NEXORA_") and key != "NEXORA_TEST_ADMIN_DSN":
            monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr("nexora.core.config.DEFAULT_CONFIG_FILE", tmp_path / "missing.toml")


def _with_database(dsn: str, name: str) -> str:
    base, _, _ = dsn.rpartition("/")
    return f"{base}/{name}"


@pytest.fixture(scope="session")
def database_name() -> Iterator[str]:
    name = f"nexora_test_{secrets.token_hex(4)}"

    async def _create() -> None:
        conn = await asyncpg.connect(ADMIN_DSN)
        try:
            await conn.execute(f'CREATE DATABASE "{name}"')
        finally:
            await conn.close()

    async def _drop() -> None:
        conn = await asyncpg.connect(ADMIN_DSN)
        try:
            await conn.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
        finally:
            await conn.close()

    asyncio.run(_create())
    yield name
    asyncio.run(_drop())


@pytest.fixture(scope="session")
def database_dsn(database_name: str) -> str:
    return _with_database(ADMIN_DSN, database_name)


_KEY_DIR = Path(tempfile.mkdtemp(prefix="nexora-test-key-"))
TEST_MASTER_KEY = _KEY_DIR / "master.key"
TEST_MASTER_KEY.write_text(generate_master_key(), encoding="ascii")
TEST_MASTER_KEY.chmod(0o400)


def make_settings(dsn: str, **overrides: object) -> Settings:
    sqlalchemy_dsn = dsn.replace("postgresql://", "postgresql+asyncpg://", 1)
    data: dict[str, object] = {
        "environment": "test",
        "database": {"url": sqlalchemy_dsn},
        "security": {"master_key_file": str(TEST_MASTER_KEY)},
    }
    data.update(overrides)
    return Settings.model_validate(data)


@pytest.fixture(scope="session")
def settings(database_dsn: str) -> Settings:
    return make_settings(database_dsn)


@pytest.fixture(scope="session")
def migrated_settings(settings: Settings) -> Settings:
    migrate.upgrade(settings)
    return settings


@pytest.fixture
async def app(migrated_settings: Settings) -> AsyncIterator[FastAPI]:
    application = create_app(migrated_settings)
    async with application.router.lifespan_context(application):
        yield application


@pytest.fixture
async def client(app: FastAPI) -> AsyncIterator[AsyncClient]:
    transport = ASGITransport(app=app, raise_app_exceptions=False)
    async with AsyncClient(transport=transport, base_url="https://testserver") as ac:
        yield ac


@pytest.fixture
def fresh_db() -> Iterator[str]:
    """Eigene, leere Datenbank für Migrationstests (unabhängig von der Session-DB)."""
    name = f"nexora_mig_{secrets.token_hex(4)}"

    async def _exec(sql: str) -> None:
        conn = await asyncpg.connect(ADMIN_DSN)
        try:
            await conn.execute(sql)
        finally:
            await conn.close()

    asyncio.run(_exec(f'CREATE DATABASE "{name}"'))
    yield _with_database(ADMIN_DSN, name)
    asyncio.run(_exec(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
