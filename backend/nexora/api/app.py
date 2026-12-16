"""FastAPI-Anwendung (Factory)."""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from nexora import __version__
from nexora.api.routes import health
from nexora.core.config import Settings
from nexora.core.errors import register_error_handlers
from nexora.core.middleware import RequestIdMiddleware, SecurityHeadersMiddleware
from nexora.db.session import create_engine

logger = logging.getLogger(__name__)

API_PREFIX = "/api/v1"


def create_app(settings: Settings) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        app.state.engine = create_engine(settings.database)
        logger.info(
            "Nexora-API gestartet",
            extra={"version": __version__, "database": settings.database.masked_url()},
        )
        try:
            yield
        finally:
            await app.state.engine.dispose()
            logger.info("Nexora-API beendet")

    # Die OpenAPI-Beschreibung ist in Produktion abgeschaltet; ab Phase 2 nur für Admins.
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

    register_error_handlers(app)
    app.include_router(health.router, prefix=API_PREFIX)

    # Reihenfolge: zuletzt hinzugefügt = äußerste Schicht.
    app.add_middleware(SecurityHeadersMiddleware)
    app.add_middleware(RequestIdMiddleware)
    return app
