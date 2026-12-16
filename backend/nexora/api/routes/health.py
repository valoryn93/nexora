"""Öffentlicher Health-Endpunkt.

Gibt bewusst weder Version noch Fehlerdetails preis; er ist ohne Anmeldung
erreichbar und für externe Überwachung (z. B. Uptime Kuma) gedacht.
"""

from __future__ import annotations

import logging
from typing import Literal

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel
from sqlalchemy.exc import SQLAlchemyError

from nexora.db.session import ping

logger = logging.getLogger(__name__)

router = APIRouter(tags=["system"])


class HealthResponse(BaseModel):
    status: Literal["ok", "degraded"]
    database: Literal["ok", "unavailable"]


@router.get("/health", response_model=HealthResponse)
@router.head("/health", response_model=HealthResponse, include_in_schema=False)
async def health(request: Request, response: Response) -> HealthResponse:
    try:
        await ping(request.app.state.engine)
    except (TimeoutError, OSError, SQLAlchemyError) as exc:
        logger.warning(
            "Health-Check: Datenbank nicht erreichbar",
            extra={"error_type": type(exc).__name__},
        )
        response.status_code = 503
        return HealthResponse(status="degraded", database="unavailable")
    return HealthResponse(status="ok", database="ok")
