"""Anmeldung, Abmeldung, eigenes Konto, Sessions und Zwei-Faktor-Anmeldung."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Request, Response, status
from sqlalchemy import select

from nexora.api.cookies import SESSION_COOKIE, clear_session_cookies, set_session_cookies
from nexora.api.deps import Auth, Client, Db, PendingPrincipal, SessionPrincipal, UserPrincipal
from nexora.api.schemas import (
    LoginIn,
    LoginOut,
    MeOut,
    MfaIn,
    MfaOut,
    PasswordChangeIn,
    PasswordConfirmIn,
    RecoveryCodesOut,
    SessionOut,
    TotpConfirmIn,
    TotpProtectedIn,
    TotpSetupOut,
)
from nexora.core.errors import NotFoundError
from nexora.db.models import AuthSession, User
from nexora.security import tokens
from nexora.services import audit

router = APIRouter(prefix="/auth", tags=["auth"])


def _me(user: User) -> MeOut:
    return MeOut(
        id=user.id,
        username=user.username,
        display_name=user.display_name,
        role=user.role,
        must_change_password=user.must_change_password,
        totp_enabled=user.totp_enabled,
        can_reveal_secrets=user.can_reveal_secrets,
    )


@router.post("/login", response_model=LoginOut)
async def login(
    body: LoginIn, request: Request, response: Response, db: Db, auth: Auth, client: Client
) -> LoginOut:
    # Eine vorhandene Session wird ersetzt (Schutz vor Session Fixation).
    old_token = request.cookies.get(SESSION_COOKIE)
    result = await auth.login(db, body.username, body.password, client)
    if old_token:
        old = (
            await db.execute(
                select(AuthSession).where(AuthSession.token_hash == tokens.hash_token(old_token))
            )
        ).scalar_one_or_none()
        if old is not None:
            await db.delete(old)
    set_session_cookies(response, result.issued)
    if result.mfa_required:
        return LoginOut(status="totp_required")
    return LoginOut(status="ok", user=_me(result.user))


@router.post("/login/totp", response_model=MfaOut)
async def login_totp(
    body: MfaIn,
    response: Response,
    principal: PendingPrincipal,
    db: Db,
    auth: Auth,
    client: Client,
) -> MfaOut:
    issued, remaining = await auth.complete_mfa(
        db,
        principal.session,
        principal.user,
        client,
        code=body.code,
        recovery_code=body.recovery_code,
    )
    set_session_cookies(response, issued)
    return MfaOut(user=_me(principal.user), remaining_recovery_codes=remaining)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(request: Request, db: Db, auth: Auth, client: Client) -> Response:
    """Abmelden. Funktioniert auch mit abgelaufener Session (löscht dann nur die Cookies)."""
    response = Response(status_code=status.HTTP_204_NO_CONTENT)
    token = request.cookies.get(SESSION_COOKIE)
    if token:
        row = (
            await db.execute(
                select(AuthSession, User)
                .join(User, User.id == AuthSession.user_id)
                .where(AuthSession.token_hash == tokens.hash_token(token))
            )
        ).first()
        if row is not None:
            session, user = row
            await auth.revoke_session(db, session)
            await audit.record(
                db,
                "auth.logout",
                actor=user,
                object_type="user",
                object_id=user.id,
                ip=client.ip,
            )
    clear_session_cookies(response)
    return response


@router.get("/me", response_model=MeOut)
async def me(principal: SessionPrincipal) -> MeOut:
    return _me(principal.user)


@router.post("/password", status_code=status.HTTP_204_NO_CONTENT)
async def change_password(
    body: PasswordChangeIn, principal: SessionPrincipal, db: Db, auth: Auth, client: Client
) -> Response:
    issued = await auth.change_password(
        db, principal.user, body.current_password, body.new_password, client
    )
    response = Response(status_code=status.HTTP_204_NO_CONTENT)
    set_session_cookies(response, issued)
    return response


@router.get("/sessions", response_model=list[SessionOut])
async def list_sessions(principal: UserPrincipal, db: Db, auth: Auth) -> list[SessionOut]:
    sessions = await auth.list_sessions(db, principal.user.id)
    return [SessionOut.of(s, current=s.id == principal.session.id) for s in sessions]


@router.delete("/sessions/{session_id}", status_code=status.HTTP_204_NO_CONTENT)
async def revoke_session(
    session_id: uuid.UUID, principal: UserPrincipal, db: Db, auth: Auth, client: Client
) -> Response:
    session = await db.get(AuthSession, session_id)
    if session is None or session.user_id != principal.user.id:
        raise NotFoundError("Sitzung nicht gefunden.")
    await auth.revoke_session(db, session)
    await audit.record(
        db,
        "auth.session_revoked",
        actor=principal.user,
        object_type="session",
        object_id=session_id,
        ip=client.ip,
    )
    response = Response(status_code=status.HTTP_204_NO_CONTENT)
    if session_id == principal.session.id:
        clear_session_cookies(response)
    return response


@router.post("/totp/setup", response_model=TotpSetupOut)
async def totp_setup(
    body: PasswordConfirmIn, principal: UserPrincipal, db: Db, auth: Auth, client: Client
) -> TotpSetupOut:
    setup = await auth.start_totp_setup(db, principal.user, body.password, client)
    return TotpSetupOut(secret=setup.secret, uri=setup.uri, qr_data_uri=setup.qr_data_uri)


@router.post("/totp/confirm", response_model=RecoveryCodesOut)
async def totp_confirm(
    body: TotpConfirmIn, principal: UserPrincipal, db: Db, auth: Auth, client: Client
) -> RecoveryCodesOut:
    codes = await auth.confirm_totp(db, principal.user, body.code, client)
    return RecoveryCodesOut(recovery_codes=codes)


@router.post("/totp/disable", status_code=status.HTTP_204_NO_CONTENT)
async def totp_disable(
    body: TotpProtectedIn, principal: UserPrincipal, db: Db, auth: Auth, client: Client
) -> Response:
    await auth.disable_totp(db, principal.user, body.password, body.code, client)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/totp/recovery-codes", response_model=RecoveryCodesOut)
async def totp_recovery_codes(
    body: TotpProtectedIn, principal: UserPrincipal, db: Db, auth: Auth, client: Client
) -> RecoveryCodesOut:
    codes = await auth.regenerate_recovery_codes(
        db, principal.user, body.password, body.code, client
    )
    return RecoveryCodesOut(recovery_codes=codes)
