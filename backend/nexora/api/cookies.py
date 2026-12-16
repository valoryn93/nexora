"""Cookies für Session und CSRF-Schutz.

``__Host-``-Präfix: nur über HTTPS, ohne Domain-Attribut, Pfad ``/`` – Subdomains
können die Cookies weder setzen noch überschreiben.
"""

from __future__ import annotations

from typing import Final

from starlette.responses import Response

from nexora.services.auth import IssuedSession

SESSION_COOKIE: Final = "__Host-nexora_session"
CSRF_COOKIE: Final = "__Host-nexora_csrf"
CSRF_HEADER: Final = "x-csrf-token"


def set_session_cookies(response: Response, issued: IssuedSession) -> None:
    # Ohne max_age: Session-Cookie, endet mit dem Browser. Die serverseitige
    # Gültigkeit (Leerlauf, Höchstdauer) wird unabhängig davon geprüft.
    response.set_cookie(
        SESSION_COOKIE, issued.token, httponly=True, secure=True, samesite="strict", path="/"
    )
    # Für das Frontend lesbar, damit es den Wert als Header zurücksenden kann.
    response.set_cookie(
        CSRF_COOKIE, issued.csrf_token, httponly=False, secure=True, samesite="strict", path="/"
    )


def clear_session_cookies(response: Response) -> None:
    for name, httponly in ((SESSION_COOKIE, True), (CSRF_COOKIE, False)):
        response.delete_cookie(name, path="/", secure=True, httponly=httponly, samesite="strict")
