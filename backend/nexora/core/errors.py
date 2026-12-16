"""Fehlermodell nach RFC 9457 (Problem Details for HTTP APIs).

Domänenfehler erben von :class:`NexoraError` und tragen einen stabilen,
maschinenlesbaren ``code``. Unerwartete Fehler erreichen den Client nur als
generische Meldung mit Fehler-ID; die Details stehen im Log.
"""

from __future__ import annotations

import logging
import uuid
from http import HTTPStatus
from typing import Any, ClassVar

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

PROBLEM_JSON = "application/problem+json"

logger = logging.getLogger(__name__)


class NexoraError(Exception):
    """Basisklasse aller erwarteten Fehler."""

    status: ClassVar[int] = HTTPStatus.INTERNAL_SERVER_ERROR
    code: ClassVar[str] = "internal_error"
    title: ClassVar[str] = "Interner Fehler"

    def __init__(self, detail: str | None = None, **extra: Any) -> None:
        super().__init__(detail or self.title)
        self.detail = detail
        self.extra = extra


class NotFoundError(NexoraError):
    status = HTTPStatus.NOT_FOUND
    code = "not_found"
    title = "Nicht gefunden"


class ConflictError(NexoraError):
    status = HTTPStatus.CONFLICT
    code = "conflict"
    title = "Konflikt"


class ServiceUnavailableError(NexoraError):
    status = HTTPStatus.SERVICE_UNAVAILABLE
    code = "service_unavailable"
    title = "Dienst nicht verfügbar"


def problem(
    status: int,
    code: str,
    title: str,
    detail: str | None = None,
    **extra: Any,
) -> JSONResponse:
    body: dict[str, Any] = {"type": "about:blank", "status": status, "code": code, "title": title}
    if detail:
        body["detail"] = detail
    body.update(extra)
    return JSONResponse(body, status_code=status, media_type=PROBLEM_JSON)


async def _handle_nexora_error(_: Request, exc: Exception) -> JSONResponse:
    if not isinstance(exc, NexoraError):  # pragma: no cover - Registrierung garantiert den Typ
        raise TypeError(type(exc).__name__)
    if exc.status >= HTTPStatus.INTERNAL_SERVER_ERROR:
        logger.error("Anfrage fehlgeschlagen: %s", exc.code, extra={"error_code": exc.code})
    return problem(exc.status, exc.code, exc.title, exc.detail, **exc.extra)


async def _handle_http_error(_: Request, exc: Exception) -> JSONResponse:
    if not isinstance(
        exc, StarletteHTTPException
    ):  # pragma: no cover - Registrierung garantiert den Typ
        raise TypeError(type(exc).__name__)
    try:
        title = HTTPStatus(exc.status_code).phrase
    except ValueError:
        title = "Fehler"
    code = {404: "not_found", 405: "method_not_allowed"}.get(exc.status_code, "http_error")
    detail = exc.detail if isinstance(exc.detail, str) and exc.detail != title else None
    response = problem(exc.status_code, code, title, detail)
    if exc.headers:
        response.headers.update(exc.headers)
    return response


async def _handle_validation_error(_: Request, exc: Exception) -> JSONResponse:
    if not isinstance(
        exc, RequestValidationError
    ):  # pragma: no cover - Registrierung garantiert den Typ
        raise TypeError(type(exc).__name__)
    # Eingabewerte werden bewusst nicht zurückgegeben (könnten Secrets enthalten).
    errors = [
        {
            "loc": [str(p) for p in err.get("loc", ())],
            "msg": err.get("msg", ""),
            "type": err.get("type", ""),
        }
        for err in exc.errors()
    ]
    return problem(
        HTTPStatus.UNPROCESSABLE_ENTITY,
        "validation_failed",
        "Ungültige Eingabe",
        errors=errors,
    )


async def _handle_unexpected(_: Request, exc: Exception) -> JSONResponse:
    error_id = uuid.uuid4().hex
    logger.exception("Unerwarteter Fehler", extra={"error_id": error_id}, exc_info=exc)
    return problem(
        HTTPStatus.INTERNAL_SERVER_ERROR,
        "internal_error",
        "Interner Fehler",
        "Ein unerwarteter Fehler ist aufgetreten.",
        error_id=error_id,
    )


def register_error_handlers(app: FastAPI) -> None:
    app.add_exception_handler(NexoraError, _handle_nexora_error)
    app.add_exception_handler(StarletteHTTPException, _handle_http_error)
    app.add_exception_handler(RequestValidationError, _handle_validation_error)
    app.add_exception_handler(Exception, _handle_unexpected)
