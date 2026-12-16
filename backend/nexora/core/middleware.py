"""Reine ASGI-Middlewares für Request-ID und Sicherheits-Header der API."""

from __future__ import annotations

import json
import re
import uuid
from typing import Final
from urllib.parse import urlsplit

from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from nexora.core.logging import request_id_var

REQUEST_ID_HEADER: Final = "x-request-id"
_VALID_REQUEST_ID = re.compile(r"^[A-Za-z0-9._-]{8,64}$")

# Header für API-Antworten. Die Header der ausgelieferten Weboberfläche setzt Caddy.
API_SECURITY_HEADERS: Final[dict[str, str]] = {
    "Cache-Control": "no-store",
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Content-Security-Policy": "default-src 'none'; frame-ancestors 'none'",
    "Cross-Origin-Resource-Policy": "same-origin",
}


class RequestIdMiddleware:
    """Übernimmt eine gültige eingehende Request-ID oder erzeugt eine neue."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] not in {"http", "websocket"}:
            await self.app(scope, receive, send)
            return

        incoming = None
        for name, value in scope.get("headers", []):
            if name == REQUEST_ID_HEADER.encode():
                incoming = value.decode("latin-1")
                break
        valid = incoming is not None and _VALID_REQUEST_ID.match(incoming) is not None
        request_id = incoming if valid and incoming else uuid.uuid4().hex
        token = request_id_var.set(request_id)

        async def send_with_id(message: Message) -> None:
            if message["type"] == "http.response.start":
                MutableHeaders(scope=message)[REQUEST_ID_HEADER] = request_id
            await send(message)

        try:
            await self.app(scope, receive, send_with_id)
        finally:
            request_id_var.reset(token)


class SecurityHeadersMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                for name, value in API_SECURITY_HEADERS.items():
                    headers.setdefault(name, value)
            await send(message)

        await self.app(scope, receive, send_with_headers)


MAX_BODY_BYTES: Final = 1_048_576
_UNSAFE_METHODS: Final = frozenset({"POST", "PUT", "PATCH", "DELETE"})


def _problem_response(status: int, code: str, title: str) -> tuple[Message, Message]:
    body = json.dumps(
        {"type": "about:blank", "status": status, "code": code, "title": title}
    ).encode()
    start: Message = {
        "type": "http.response.start",
        "status": status,
        "headers": [
            (b"content-type", b"application/problem+json"),
            (b"content-length", str(len(body)).encode()),
        ],
    }
    return start, {"type": "http.response.body", "body": body}


class RequestGuardMiddleware:
    """Grundschutz für schreibende API-Anfragen.

    * Herkunft: Ein vorhandener ``Origin``-Header muss zum ``Host`` passen;
      Anfragen mit ``Sec-Fetch-Site: cross-site`` werden abgelehnt.
    * Inhaltstyp: Anfragen mit Body müssen JSON senden. HTML-Formulare anderer
      Seiten können das nicht ohne CORS-Preflight, der hier nie erlaubt wird.
    * Größe: Bodys über 1 MiB werden abgelehnt.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if (
            scope["type"] != "http"
            or scope["method"] not in _UNSAFE_METHODS
            or not scope["path"].startswith("/api/")
        ):
            await self.app(scope, receive, send)
            return

        headers = {k.decode("latin-1"): v.decode("latin-1") for k, v in scope["headers"]}
        rejection = self._check(headers)
        if rejection is not None:
            start, body = _problem_response(*rejection)
            await send(start)
            await send(body)
            return
        await self.app(scope, receive, send)

    @staticmethod
    def _check(headers: dict[str, str]) -> tuple[int, str, str] | None:
        origin = headers.get("origin")
        host = headers.get("host", "")
        if origin is not None and (origin == "null" or urlsplit(origin).netloc != host):
            return 403, "origin_mismatch", "Anfrage von fremder Herkunft abgelehnt"
        if headers.get("sec-fetch-site") == "cross-site":
            return 403, "origin_mismatch", "Anfrage von fremder Herkunft abgelehnt"

        length = headers.get("content-length")
        if "transfer-encoding" in headers:
            # Browser senden JSON immer mit Content-Length; ohne Länge ließe sich
            # die Größenbegrenzung umgehen.
            return 411, "length_required", "Content-Length erforderlich"
        if length is not None:
            if not length.isdigit():
                return 400, "bad_request", "Ungültige Content-Length"
            if int(length) > MAX_BODY_BYTES:
                return 413, "payload_too_large", "Anfrage zu groß"
        has_body = length is not None and int(length) > 0
        if has_body:
            media_type = headers.get("content-type", "").split(";", 1)[0].strip().lower()
            if media_type != "application/json":
                return 415, "unsupported_media_type", "Nur application/json wird akzeptiert"
        return None
