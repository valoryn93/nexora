from __future__ import annotations

import asyncio
import json
import secrets
from collections.abc import Iterator
from pathlib import Path

import asyncpg
import pytest

from nexora import __version__
from nexora.cli import EXIT_CONFIG, EXIT_ERROR, EXIT_OK, main
from nexora.core.config import Settings
from nexora.db import migrate
from tests.conftest import ADMIN_DSN, _with_database, make_settings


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


def _fetch(dsn: str, sql: str) -> list[asyncpg.Record]:
    async def _run() -> list[asyncpg.Record]:
        conn = await asyncpg.connect(dsn)
        try:
            return list(await conn.fetch(sql))
        finally:
            await conn.close()

    return asyncio.run(_run())


def test_upgrade_downgrade_upgrade(fresh_db: str) -> None:
    settings = make_settings(fresh_db)
    assert migrate.current_revision(settings) is None

    migrate.upgrade(settings)
    assert migrate.current_revision(settings) == "0001_initial"
    rows = _fetch(fresh_db, "SELECT value FROM app_setting WHERE key = 'installation_id'")
    first_id = json.loads(rows[0]["value"])
    assert len(first_id) == 36

    migrate.downgrade(settings, "base")
    assert migrate.current_revision(settings) is None
    assert _fetch(fresh_db, "SELECT to_regclass('app_setting') AS t")[0]["t"] is None

    migrate.upgrade(settings)
    assert migrate.current_revision(settings) == "0001_initial"


def test_upgrade_is_idempotent(fresh_db: str) -> None:
    settings = make_settings(fresh_db)
    migrate.upgrade(settings)
    migrate.upgrade(settings)
    rows = _fetch(fresh_db, "SELECT count(*) AS n FROM app_setting")
    assert rows[0]["n"] == 1


def test_setting_key_constraint(migrated_settings: Settings, database_dsn: str) -> None:
    with pytest.raises(asyncpg.CheckViolationError):
        _fetch(database_dsn, "INSERT INTO app_setting (key, value) VALUES ('Böse Taste', '1')")


def test_cli_version(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["version"]) == EXIT_OK
    assert capsys.readouterr().out.strip() == __version__


def _write_config(tmp_path: Path, dsn: str) -> Path:
    url = dsn.replace("postgresql://", "postgresql+asyncpg://", 1)
    cfg = tmp_path / "nexora.toml"
    cfg.write_text(
        f'environment = "test"\n[database]\nurl = "{url}"\n[logging]\nformat = "text"\n',
        encoding="utf-8",
    )
    return cfg


def test_cli_migrate_and_status(
    fresh_db: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("NEXORA_CONFIG_FILE", str(_write_config(tmp_path, fresh_db)))
    assert main(["migrate"]) == EXIT_OK
    assert "0001_initial" in capsys.readouterr().out

    assert main(["status"]) == EXIT_OK
    status = json.loads(capsys.readouterr().out)
    assert status["database_revision"] == "0001_initial"
    assert status["version"] == __version__
    assert len(status["installation_id"]) == 36


def test_cli_check_config_masks_password(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv(
        "NEXORA_CONFIG_FILE", str(_write_config(tmp_path, "postgresql://u:geheim@db/x"))
    )
    assert main(["check-config"]) == EXIT_OK
    out = capsys.readouterr().out
    assert "geheim" not in out
    assert "u:***@db" in out


def test_cli_invalid_config(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    cfg = tmp_path / "nexora.toml"
    cfg.write_text("unbekannt = 1\n", encoding="utf-8")
    monkeypatch.setenv("NEXORA_CONFIG_FILE", str(cfg))
    assert main(["check-config"]) == EXIT_CONFIG
    assert "unbekannt" in capsys.readouterr().err


def test_cli_migrate_unreachable_db_fails_cleanly(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    cfg = _write_config(tmp_path, "postgresql://u:geheim@127.0.0.1:1/x")
    monkeypatch.setenv("NEXORA_CONFIG_FILE", str(cfg))
    assert main(["migrate"]) == EXIT_ERROR
    captured = capsys.readouterr()
    assert "geheim" not in captured.err
    assert "geheim" not in captured.out
