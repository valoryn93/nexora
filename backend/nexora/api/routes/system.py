"""Systeminformationen für Administratoren."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request

from nexora import __version__
from nexora.api.deps import AdminPrincipal

router = APIRouter(prefix="/system", tags=["system"])


@router.get("/openapi.json", include_in_schema=False)
async def openapi(request: Request, _: AdminPrincipal) -> dict[str, Any]:
    """API-Beschreibung (OpenAPI 3); in Produktion nur für Administratoren abrufbar."""
    schema: dict[str, Any] = request.app.openapi()
    return schema


@router.get("/version")
async def version(_: AdminPrincipal) -> dict[str, str]:
    return {"version": __version__}
