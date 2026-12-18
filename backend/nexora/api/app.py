"""FastAPI-Anwendung (Factory)."""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from sqlalchemy.ext.asyncio import async_sessionmaker

from nexora import __version__
from nexora.api.routes import (
    assets,
    audit,
    auth,
    clients,
    discovery,
    docs,
    emergency,
    health,
    jobs,
    knowledge,
    networks,
    reports,
    search,
    snmp,
    ssh,
    system,
    topology,
    update,
    users,
)
from nexora.core.config import Settings
from nexora.core.errors import register_error_handlers
from nexora.core.middleware import (
    RequestGuardMiddleware,
    RequestIdMiddleware,
    SecurityHeadersMiddleware,
)
from nexora.db.session import create_engine
from nexora.security.secretbox import SecretBox, load_master_key
from nexora.services.auth import AuthService
from nexora.services.secrets import SecretStore

logger = logging.getLogger(__name__)

API_PREFIX = "/api/v1"


def create_app(settings: Settings) -> FastAPI:
    # Ohne gültigen Master-Schlüssel startet Nexora nicht (Fehler sofort sichtbar).
    master_key = load_master_key(
        settings.security.master_key_file, enforce_permissions=settings.is_production
    )
    store = SecretStore(SecretBox(master_key))

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        app.state.engine = create_engine(settings.database)
        app.state.session_factory = async_sessionmaker(app.state.engine, expire_on_commit=False)
        logger.info(
            "Nexora-API gestartet",
            extra={"version": __version__, "database": settings.database.masked_url()},
        )
        try:
            yield
        finally:
            await app.state.engine.dispose()
            logger.info("Nexora-API beendet")

    # Die OpenAPI-Beschreibung gibt es in Produktion nur über /system/openapi.json (Admins).
    docs_enabled = not settings.is_production
    app = FastAPI(
        title="Nexora",
        version=__version__,
        lifespan=lifespan,
        openapi_url=f"{API_PREFIX}/openapi.json" if docs_enabled else None,
        docs_url=f"{API_PREFIX}/docs" if docs_enabled else None,
        redoc_url=None,
    )
    app.state.settings = settings
    app.state.secret_store = store
    app.state.auth = AuthService(settings.security, store)

    register_error_handlers(app)
    for module in (
        health,
        auth,
        users,
        audit,
        update,
        system,
        assets,
        networks,
        reports,
        jobs,
        discovery,
        docs,
        ssh,
        clients,
        snmp,
        topology,
        search,
        knowledge,
        emergency,
    ):
        app.include_router(module.router, prefix=API_PREFIX)

    # Reihenfolge: zuletzt hinzugefügt = äußerste Schicht.
    app.add_middleware(RequestGuardMiddleware)
    app.add_middleware(SecurityHeadersMiddleware)
    app.add_middleware(RequestIdMiddleware)
    return app
