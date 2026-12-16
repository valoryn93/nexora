"""Programmatischer Zugriff auf Alembic-Migrationen."""

from __future__ import annotations

from pathlib import Path

from alembic import command
from alembic.config import Config

from nexora.core.config import Settings

MIGRATIONS_DIR = Path(__file__).resolve().parent.parent / "migrations"


def alembic_config(settings: Settings) -> Config:
    cfg = Config()
    cfg.set_main_option("script_location", str(MIGRATIONS_DIR))
    # Die URL wird nicht in die Config geschrieben (Interpolation, Logausgabe),
    # sondern über attributes an env.py übergeben.
    cfg.attributes["database_url"] = settings.database.url.get_secret_value()
    return cfg


def upgrade(settings: Settings, revision: str = "head") -> None:
    command.upgrade(alembic_config(settings), revision)


def downgrade(settings: Settings, revision: str) -> None:
    command.downgrade(alembic_config(settings), revision)


def current_revision(settings: Settings) -> str | None:
    """Aktuelle Revision der Datenbank (``None`` bei leerer Datenbank)."""
    import asyncio

    from alembic.runtime.migration import MigrationContext
    from sqlalchemy import Connection

    from nexora.db.session import create_engine

    async def _read() -> str | None:
        engine = create_engine(settings.database)
        try:
            async with engine.connect() as conn:

                def _get(sync_conn: Connection) -> str | None:
                    return MigrationContext.configure(sync_conn).get_current_revision()

                return await conn.run_sync(_get)
        finally:
            await engine.dispose()

    return asyncio.run(_read())
