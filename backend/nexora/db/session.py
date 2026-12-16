"""Datenbank-Engine (SQLAlchemy 2, asyncpg)."""

from __future__ import annotations

import asyncio

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from nexora import __version__
from nexora.core.config import DatabaseSettings


def create_engine(settings: DatabaseSettings) -> AsyncEngine:
    return create_async_engine(
        settings.url.get_secret_value(),
        pool_size=settings.pool_size,
        max_overflow=settings.max_overflow,
        pool_pre_ping=True,
        connect_args={
            "timeout": settings.connect_timeout_seconds,
            "server_settings": {
                "application_name": f"nexora/{__version__}",
                "statement_timeout": str(settings.statement_timeout_ms),
                "timezone": "UTC",
            },
        },
    )


async def ping(engine: AsyncEngine, timeout_seconds: float = 2.0) -> None:
    """Prüft die Datenbankverbindung.

    Wirft bei Zeitüberschreitung ``TimeoutError`` und bei Verbindungsfehlern die
    Ausnahme des Treibers; der Aufrufer entscheidet über Logging und Statuscode.
    """
    async with asyncio.timeout(timeout_seconds), engine.connect() as conn:
        await conn.execute(text("SELECT 1"))
