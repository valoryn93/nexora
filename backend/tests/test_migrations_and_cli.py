from __future__ import annotations

import asyncio
import json
from pathlib import Path

import asyncpg
import pytest

from nexora import __version__
from nexora.cli import EXIT_CONFIG, EXIT_ERROR, EXIT_OK, main
from nexora.core.config import Settings
from nexora.db import migrate
from tests.conftest import make_settings


def _fetch(dsn: str, sql: str) -> list[asyncpg.Record]:
    async def _run() -> list[asyncpg.Record]:
        conn = await asyncpg.connect(dsn)
        try:
            return list(await conn.fetch(sql))
        finally:
            await conn.close()

    return asyncio.run(_run())


HEAD = "0011_access_passwords"


def test_upgrade_downgrade_upgrade(fresh_db: str) -> None:
    settings = make_settings(fresh_db)
    assert migrate.current_revision(settings) is None

    migrate.upgrade(settings, "0001_initial")
    assert migrate.current_revision(settings) == "0001_initial"
    rows = _fetch(fresh_db, "SELECT value FROM app_setting WHERE key = 'installation_id'")
    first_id = json.loads(rows[0]["value"])
    assert len(first_id) == 36

    migrate.downgrade(settings, "base")
    assert migrate.current_revision(settings) is None
    assert _fetch(fresh_db, "SELECT to_regclass('app_setting') AS t")[0]["t"] is None

    migrate.upgrade(settings)
    assert migrate.current_revision(settings) == HEAD
    migrate.downgrade(settings, "0001_initial")
    assert _fetch(fresh_db, "SELECT to_regclass('app_user') AS t")[0]["t"] is None
    assert (
        _fetch(fresh_db, "SELECT count(*) AS n FROM pg_type WHERE typname = 'user_role'")[0]["n"]
        == 0
    )
    migrate.upgrade(settings)
    assert migrate.current_revision(settings) == HEAD


def test_models_match_migrations(fresh_db: str) -> None:
    """Regressionsschutz: ORM-Modelle und Migrationen dürfen nicht auseinanderlaufen."""
    from alembic.autogenerate import compare_metadata
    from alembic.runtime.migration import MigrationContext
    from sqlalchemy import Connection
    from sqlalchemy.ext.asyncio import create_async_engine

    import nexora.db.models  # noqa: F401
    from nexora.db.base import Base

    settings = make_settings(fresh_db)
    migrate.upgrade(settings)

    def _diff(conn: Connection) -> list[object]:
        ctx = MigrationContext.configure(conn, opts={"compare_type": True})
        return list(compare_metadata(ctx, Base.metadata))

    async def _run() -> list[object]:
        engine = create_async_engine(settings.database.url.get_secret_value())
        try:
            async with engine.connect() as conn:
                return await conn.run_sync(_diff)
        finally:
            await engine.dispose()

    assert asyncio.run(_run()) == []


def test_audit_log_is_append_only(fresh_db: str) -> None:
    migrate.upgrade(make_settings(fresh_db))
    _fetch(fresh_db, "INSERT INTO audit_event (action) VALUES ('test.event')")
    for sql in (
        "UPDATE audit_event SET action = 'x'",
        "DELETE FROM audit_event",
        "TRUNCATE audit_event",
    ):
        with pytest.raises(asyncpg.InsufficientPrivilegeError):
            _fetch(fresh_db, sql)
    assert _fetch(fresh_db, "SELECT count(*) AS n FROM audit_event")[0]["n"] == 1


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
    assert HEAD in capsys.readouterr().out

    assert main(["status"]) == EXIT_OK
    status = json.loads(capsys.readouterr().out)
    assert status["database_revision"] == HEAD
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


def test_cli_check_secrets(
    fresh_db: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from sqlalchemy.ext.asyncio import async_sessionmaker

    from nexora.db.session import create_engine
    from nexora.jobs.discovery import secret_store
    from nexora.security.secretbox import generate_master_key

    settings = make_settings(fresh_db)
    migrate.upgrade(settings)

    async def _store_secret() -> None:
        engine = create_engine(settings.database)
        try:
            async with async_sessionmaker(engine)() as db:
                await secret_store(settings).create(db, "test", "geheim")
                await db.commit()
        finally:
            await engine.dispose()

    asyncio.run(_store_secret())
    cfg = _write_config(tmp_path, fresh_db)
    good = (
        cfg.read_text() + f'[security]\nmaster_key_file = "{settings.security.master_key_file}"\n'
    )
    cfg.write_text(good, encoding="utf-8")
    monkeypatch.setenv("NEXORA_CONFIG_FILE", str(cfg))
    assert main(["check-secrets"]) == EXIT_OK
    assert "1 Geheimnis(se) lesbar" in capsys.readouterr().out

    other = tmp_path / "anderer.key"
    other.write_text(generate_master_key(), encoding="ascii")
    other.chmod(0o400)
    cfg.write_text(
        good.replace(str(settings.security.master_key_file), str(other)), encoding="utf-8"
    )
    assert main(["check-secrets"]) == EXIT_ERROR
    assert "passt nicht" in capsys.readouterr().err
