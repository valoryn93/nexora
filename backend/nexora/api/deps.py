"""FastAPI-Abhängigkeiten: Datenbank-Transaktion, Client-Infos, Anmeldung, Rollen."""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from nexora.api.cookies import CSRF_HEADER, SESSION_COOKIE
from nexora.core.errors import (
    AuthenticationRequired,
    CsrfError,
    ForbiddenError,
    NexoraError,
    PasswordChangeRequired,
    PreconditionRequired,
    ValidationFailed,
)
from nexora.db.models import AuthSession, Role, User
from nexora.services.auth import AuthService, ClientInfo

SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})


async def get_db(request: Request) -> AsyncIterator[AsyncSession]:
    """Eine Transaktion pro Anfrage: Commit bei Erfolg, sonst Rollback.

    Ausnahme: Fehler mit ``commit=True`` (z. B. gescheiterte Anmeldung) schreiben
    die bis dahin gemachten Änderungen (Fehlversuchszähler, Audit) fest.
    """
    async with request.app.state.session_factory() as session:
        try:
            yield session
        except NexoraError as exc:
            if exc.commit:
                await session.commit()
            else:
                await session.rollback()
            raise
        except BaseException:
            await session.rollback()
            raise
        else:
            await session.commit()


def get_auth(request: Request) -> AuthService:
    service: AuthService = request.app.state.auth
    return service


def get_client(request: Request) -> ClientInfo:
    return ClientInfo(
        ip=request.client.host if request.client else None,
        user_agent=request.headers.get("user-agent"),
    )


Db = Annotated[AsyncSession, Depends(get_db)]
Auth = Annotated[AuthService, Depends(get_auth)]
Client = Annotated[ClientInfo, Depends(get_client)]


@dataclass(frozen=True)
class Principal:
    session: AuthSession
    user: User


async def _resolve(request: Request, db: Db, auth: Auth) -> Principal:
    session, user = await auth.resolve_session(db, request.cookies.get(SESSION_COOKIE))
    if request.method not in SAFE_METHODS and not auth.csrf_valid(
        session, request.headers.get(CSRF_HEADER)
    ):
        raise CsrfError()
    return Principal(session=session, user=user)


async def pending_principal(principal: Annotated[Principal, Depends(_resolve)]) -> Principal:
    """Nur Sitzungen, bei denen der zweite Faktor noch aussteht."""
    if not principal.session.mfa_pending:
        raise ForbiddenError("Für diese Sitzung ist kein zweiter Faktor ausstehend.")
    return principal


async def session_principal(principal: Annotated[Principal, Depends(_resolve)]) -> Principal:
    """Vollständig angemeldet; Passwortwechsel darf noch ausstehen."""
    if principal.session.mfa_pending:
        raise AuthenticationRequired("Der zweite Faktor steht noch aus.")
    return principal


async def user_principal(
    principal: Annotated[Principal, Depends(session_principal)],
) -> Principal:
    """Vollständig angemeldet und kein Passwortwechsel ausstehend."""
    if principal.user.must_change_password:
        raise PasswordChangeRequired("Bitte zuerst das Passwort ändern.")
    return principal


async def admin_principal(principal: Annotated[Principal, Depends(user_principal)]) -> Principal:
    if principal.user.role != Role.ADMIN:
        raise ForbiddenError("Diese Aktion ist Administratoren vorbehalten.")
    return principal


PendingPrincipal = Annotated[Principal, Depends(pending_principal)]
SessionPrincipal = Annotated[Principal, Depends(session_principal)]
UserPrincipal = Annotated[Principal, Depends(user_principal)]
AdminPrincipal = Annotated[Principal, Depends(admin_principal)]


def parse_if_match(value: str | None) -> int:
    """Versionsnummer aus dem Header ``If-Match`` (optimistische Sperre)."""
    if value is None:
        raise PreconditionRequired("Header 'If-Match' mit der Version des Datensatzes fehlt.")
    cleaned = value.strip().removeprefix("W/").strip('"')
    if not cleaned.isdigit():
        raise ValidationFailed("Header 'If-Match' muss die Versionsnummer enthalten.")
    return int(cleaned)
