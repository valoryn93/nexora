"""Anmeldung, Sessions, Passwortwechsel und zweiter Faktor (TOTP)."""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from nexora.core import clock
from nexora.core.config import SecuritySettings
from nexora.core.errors import (
    AuthenticationRequired,
    ConflictError,
    InvalidCredentials,
    RateLimited,
    ValidationFailed,
)
from nexora.db.models import AuthSession, RecoveryCode, User
from nexora.security import passwords, tokens, totp
from nexora.security.ratelimit import RateLimiter
from nexora.services import audit
from nexora.services.secrets import SecretStore

USERNAME_PATTERN = re.compile(r"[a-z0-9][a-z0-9._-]{1,62}")
TOTP_PURPOSE = "totp"
RECOVERY_CODE_COUNT = 10
MFA_PENDING_MINUTES = 5
# last_seen_at wird höchstens einmal pro Minute geschrieben.
TOUCH_INTERVAL = timedelta(seconds=60)


@dataclass(frozen=True)
class IssuedSession:
    """Neu ausgestellte Session; die Klartext-Tokens gehen nur einmal an den Client."""

    session: AuthSession
    token: str
    csrf_token: str


@dataclass(frozen=True)
class ClientInfo:
    ip: str | None
    user_agent: str | None


@dataclass(frozen=True)
class LoginResult:
    user: User
    issued: IssuedSession
    mfa_required: bool


@dataclass(frozen=True)
class TotpSetup:
    secret: str
    uri: str
    qr_data_uri: str


def normalize_username(username: str) -> str:
    return username.strip().casefold()


class AuthService:
    def __init__(self, settings: SecuritySettings, store: SecretStore) -> None:
        self.settings = settings
        self.store = store
        self.login_limiter = RateLimiter(
            settings.login_rate_limit, settings.login_rate_window_seconds
        )

    # ------------------------------------------------------------------ Sessions

    async def _issue(
        self, db: AsyncSession, user: User, client: ClientInfo, *, mfa_pending: bool
    ) -> IssuedSession:
        now = clock.utcnow()
        lifetime = (
            timedelta(minutes=MFA_PENDING_MINUTES)
            if mfa_pending
            else timedelta(hours=self.settings.session_absolute_hours)
        )
        token, csrf = tokens.new_token(), tokens.new_token()
        session = AuthSession(
            token_hash=tokens.hash_token(token),
            csrf_hash=tokens.hash_token(csrf),
            user_id=user.id,
            mfa_pending=mfa_pending,
            created_at=now,
            last_seen_at=now,
            expires_at=now + lifetime,
            ip=client.ip,
            user_agent=(client.user_agent or "")[:300] or None,
        )
        db.add(session)
        await db.flush()
        return IssuedSession(session=session, token=token, csrf_token=csrf)

    async def resolve_session(
        self, db: AsyncSession, token: str | None
    ) -> tuple[AuthSession, User]:
        """Liefert Session und Benutzer zu einem Session-Token oder wirft 401."""
        if not token:
            raise AuthenticationRequired()
        row = (
            await db.execute(
                select(AuthSession, User)
                .join(User, User.id == AuthSession.user_id)
                .where(AuthSession.token_hash == tokens.hash_token(token))
            )
        ).first()
        if row is None:
            raise AuthenticationRequired()
        session, user = row
        now = clock.utcnow()
        idle_limit = timedelta(minutes=self.settings.session_idle_minutes)
        expired = session.expires_at <= now or (
            not session.mfa_pending and session.last_seen_at + idle_limit <= now
        )
        if expired or not user.is_active:
            await db.delete(session)
            await db.commit()
            raise AuthenticationRequired("Die Sitzung ist abgelaufen.")
        if not session.mfa_pending and now - session.last_seen_at >= TOUCH_INTERVAL:
            session.last_seen_at = now
        return session, user

    @staticmethod
    def csrf_valid(session: AuthSession, csrf_token: str | None) -> bool:
        if not csrf_token:
            return False
        return tokens.tokens_equal(tokens.hash_token(csrf_token).hex(), session.csrf_hash.hex())

    async def revoke_session(self, db: AsyncSession, session: AuthSession) -> None:
        await db.delete(session)

    async def revoke_user_sessions(
        self, db: AsyncSession, user_id: uuid.UUID, *, except_id: uuid.UUID | None = None
    ) -> int:
        stmt = delete(AuthSession).where(AuthSession.user_id == user_id)
        if except_id is not None:
            stmt = stmt.where(AuthSession.id != except_id)
        result = await db.execute(stmt)
        return int(result.rowcount or 0)  # type: ignore[attr-defined]

    async def list_sessions(self, db: AsyncSession, user_id: uuid.UUID) -> list[AuthSession]:
        result = await db.execute(
            select(AuthSession)
            .where(AuthSession.user_id == user_id, AuthSession.mfa_pending.is_(False))
            .order_by(AuthSession.last_seen_at.desc())
        )
        return list(result.scalars())

    async def purge_expired(self, db: AsyncSession) -> None:
        now = clock.utcnow()
        idle_cutoff = now - timedelta(minutes=self.settings.session_idle_minutes)
        await db.execute(
            delete(AuthSession).where(
                or_(
                    AuthSession.expires_at <= now,
                    (AuthSession.mfa_pending.is_(False))
                    & (AuthSession.last_seen_at <= idle_cutoff),
                )
            )
        )

    # ------------------------------------------------------------------- Anmeldung

    def check_rate_limit(self, key: str) -> None:
        if not self.login_limiter.allow(key):
            raise RateLimited(self.login_limiter.retry_after(key))

    async def _register_failure(
        self, db: AsyncSession, user: User, client: ClientInfo, reason: str
    ) -> None:
        user.failed_logins += 1
        details: dict[str, object] = {"reason": reason, "failed_logins": user.failed_logins}
        if user.failed_logins >= self.settings.login_max_failures:
            user.locked_until = clock.utcnow() + timedelta(minutes=self.settings.lockout_minutes)
            user.failed_logins = 0
            await audit.record(
                db,
                "auth.account_locked",
                actor=user,
                object_type="user",
                object_id=user.id,
                ip=client.ip,
                details={"minutes": self.settings.lockout_minutes},
            )
        await audit.record(
            db,
            "auth.login_failed",
            actor=user,
            object_type="user",
            object_id=user.id,
            ip=client.ip,
            details=details,
        )

    async def login(
        self, db: AsyncSession, username: str, password: str, client: ClientInfo
    ) -> LoginResult:
        """Prüft Benutzername und Passwort.

        Fehlschläge werden protokolliert und gezählt; ``InvalidCredentials`` trägt
        ``commit=True``, damit Zähler und Audit-Eintrag erhalten bleiben.
        """
        self.check_rate_limit(f"ip:{client.ip}")
        name = normalize_username(username)
        user = (await db.execute(select(User).where(User.username == name))).scalar_one_or_none()
        now = clock.utcnow()

        if user is None:
            passwords.verify_password(None, password)
            # Nur plausible Benutzernamen protokollieren: Wer sich vertippt, gibt
            # gelegentlich sein Passwort ins Benutzerfeld ein.
            logged_name = name if USERNAME_PATTERN.fullmatch(name) else None
            await audit.record(
                db,
                "auth.login_failed",
                actor_username=logged_name,
                ip=client.ip,
                details={"reason": "unknown_user"},
            )
            raise InvalidCredentials(commit=True)

        if user.locked_until is not None and user.locked_until > now:
            passwords.verify_password(None, password)
            await audit.record(
                db,
                "auth.login_failed",
                actor=user,
                object_type="user",
                object_id=user.id,
                ip=client.ip,
                details={"reason": "locked"},
            )
            raise InvalidCredentials(commit=True)

        ok, needs_rehash = passwords.verify_password(user.password_hash, password)
        if not ok:
            await self._register_failure(db, user, client, "wrong_password")
            raise InvalidCredentials(commit=True)
        if not user.is_active:
            await audit.record(
                db,
                "auth.login_failed",
                actor=user,
                object_type="user",
                object_id=user.id,
                ip=client.ip,
                details={"reason": "inactive"},
            )
            raise InvalidCredentials(commit=True)

        if needs_rehash:
            user.password_hash = passwords.hash_password(password)
        user.locked_until = None
        await self.purge_expired(db)

        if user.totp_enabled:
            issued = await self._issue(db, user, client, mfa_pending=True)
            await audit.record(
                db,
                "auth.password_verified",
                actor=user,
                object_type="user",
                object_id=user.id,
                ip=client.ip,
            )
            return LoginResult(user=user, issued=issued, mfa_required=True)

        user.failed_logins = 0
        user.last_login_at = now
        issued = await self._issue(db, user, client, mfa_pending=False)
        await audit.record(
            db,
            "auth.login",
            actor=user,
            object_type="user",
            object_id=user.id,
            ip=client.ip,
            details={"mfa": False},
        )
        return LoginResult(user=user, issued=issued, mfa_required=False)

    async def complete_mfa(
        self,
        db: AsyncSession,
        pending: AuthSession,
        user: User,
        client: ClientInfo,
        *,
        code: str | None,
        recovery_code: str | None,
    ) -> tuple[IssuedSession, int | None]:
        """Zweiter Faktor. Rückgabe: neue Session und ggf. verbleibende Recovery-Codes."""
        if not pending.mfa_pending:
            raise ConflictError("Für diese Sitzung ist kein zweiter Faktor ausstehend.")
        self.check_rate_limit(f"ip:{client.ip}")
        self.check_rate_limit(f"mfa:{user.id}")

        remaining: int | None = None
        if recovery_code:
            used = await self._use_recovery_code(db, user, recovery_code)
            if not used:
                await self._register_failure(db, user, client, "wrong_recovery_code")
                raise InvalidCredentials("Der Code ist ungültig.", commit=True)
            remaining = await self.remaining_recovery_codes(db, user.id)
            await audit.record(
                db,
                "auth.recovery_code_used",
                actor=user,
                object_type="user",
                object_id=user.id,
                ip=client.ip,
                details={"remaining": remaining},
            )
        else:
            step = await self._verify_totp(db, user, code or "")
            if step is None:
                await self._register_failure(db, user, client, "wrong_totp")
                raise InvalidCredentials("Der Code ist ungültig.", commit=True)
            user.totp_last_step = step

        await db.delete(pending)
        user.failed_logins = 0
        user.last_login_at = clock.utcnow()
        issued = await self._issue(db, user, client, mfa_pending=False)
        await audit.record(
            db,
            "auth.login",
            actor=user,
            object_type="user",
            object_id=user.id,
            ip=client.ip,
            details={"mfa": True, "method": "recovery_code" if recovery_code else "totp"},
        )
        return issued, remaining

    # -------------------------------------------------------------------- Passwort

    async def change_password(
        self,
        db: AsyncSession,
        user: User,
        current_password: str,
        new_password: str,
        client: ClientInfo,
    ) -> IssuedSession:
        ok, _ = passwords.verify_password(user.password_hash, current_password)
        if not ok:
            await audit.record(
                db,
                "auth.password_change_failed",
                actor=user,
                object_type="user",
                object_id=user.id,
                ip=client.ip,
            )
            raise InvalidCredentials("Das aktuelle Passwort ist falsch.", commit=True)
        if current_password == new_password:
            raise ValidationFailed("Das neue Passwort muss sich vom aktuellen unterscheiden.")
        self._validate_new_password(new_password, user.username)

        user.password_hash = passwords.hash_password(new_password)
        user.must_change_password = False
        user.password_changed_at = clock.utcnow()
        # Alle Sitzungen beenden, auch die aktuelle; der Client erhält eine neue.
        await self.revoke_user_sessions(db, user.id)
        await db.flush()
        issued = await self._issue(db, user, client, mfa_pending=False)
        await audit.record(
            db,
            "auth.password_changed",
            actor=user,
            object_type="user",
            object_id=user.id,
            ip=client.ip,
        )
        return issued

    @staticmethod
    def _validate_new_password(password: str, username: str) -> None:
        try:
            passwords.validate_password(password, username)
        except passwords.PasswordPolicyError as exc:
            raise ValidationFailed(str(exc), field="new_password") from None

    def _verify_password_or_fail(self, user: User, password: str) -> None:
        ok, _ = passwords.verify_password(user.password_hash, password)
        if not ok:
            raise InvalidCredentials("Das Passwort ist falsch.")

    # ------------------------------------------------------------------------ TOTP

    async def _verify_totp(self, db: AsyncSession, user: User, code: str) -> int | None:
        if user.totp_secret_id is None:
            return None
        secret = await self.store.read(db, user.totp_secret_id, TOTP_PURPOSE)
        return totp.verify(secret, code, user.totp_last_step)

    async def start_totp_setup(
        self, db: AsyncSession, user: User, password: str, client: ClientInfo
    ) -> TotpSetup:
        if user.totp_enabled:
            raise ConflictError("Die Zwei-Faktor-Anmeldung ist bereits aktiv.")
        self._verify_password_or_fail(user, password)
        old_secret_id = user.totp_secret_id
        secret = totp.generate_secret()
        stored = await self.store.create(db, TOTP_PURPOSE, secret)
        user.totp_secret_id = stored.id
        user.totp_last_step = None
        if old_secret_id is not None:
            await db.flush()
            await self.store.delete(db, old_secret_id)
        uri = totp.provisioning_uri(secret, user.username, self.settings.totp_issuer)
        await audit.record(
            db,
            "auth.totp_setup_started",
            actor=user,
            object_type="user",
            object_id=user.id,
            ip=client.ip,
        )
        return TotpSetup(secret=secret, uri=uri, qr_data_uri=totp.qr_svg_data_uri(uri))

    async def confirm_totp(
        self, db: AsyncSession, user: User, code: str, client: ClientInfo
    ) -> list[str]:
        if user.totp_enabled:
            raise ConflictError("Die Zwei-Faktor-Anmeldung ist bereits aktiv.")
        if user.totp_secret_id is None:
            raise ConflictError("Bitte zuerst die Einrichtung starten.")
        step = await self._verify_totp(db, user, code)
        if step is None:
            raise ValidationFailed("Der Code ist ungültig. Bitte Uhrzeit des Geräts prüfen.")
        user.totp_enabled = True
        user.totp_last_step = step
        codes = await self._new_recovery_codes(db, user)
        await audit.record(
            db,
            "auth.totp_enabled",
            actor=user,
            object_type="user",
            object_id=user.id,
            ip=client.ip,
        )
        return codes

    async def _second_factor_ok(self, db: AsyncSession, user: User, code: str) -> bool:
        step = await self._verify_totp(db, user, code)
        if step is not None:
            user.totp_last_step = step
            return True
        return await self._use_recovery_code(db, user, code)

    async def disable_totp(
        self, db: AsyncSession, user: User, password: str, code: str, client: ClientInfo
    ) -> None:
        if not user.totp_enabled:
            raise ConflictError("Die Zwei-Faktor-Anmeldung ist nicht aktiv.")
        self._verify_password_or_fail(user, password)
        if not await self._second_factor_ok(db, user, code):
            raise InvalidCredentials("Der Code ist ungültig.")
        await self.clear_totp(db, user)
        await audit.record(
            db,
            "auth.totp_disabled",
            actor=user,
            object_type="user",
            object_id=user.id,
            ip=client.ip,
        )

    async def regenerate_recovery_codes(
        self, db: AsyncSession, user: User, password: str, code: str, client: ClientInfo
    ) -> list[str]:
        if not user.totp_enabled:
            raise ConflictError("Die Zwei-Faktor-Anmeldung ist nicht aktiv.")
        self._verify_password_or_fail(user, password)
        if not await self._second_factor_ok(db, user, code):
            raise InvalidCredentials("Der Code ist ungültig.")
        codes = await self._new_recovery_codes(db, user)
        await audit.record(
            db,
            "auth.recovery_codes_regenerated",
            actor=user,
            object_type="user",
            object_id=user.id,
            ip=client.ip,
        )
        return codes

    async def clear_totp(self, db: AsyncSession, user: User) -> None:
        secret_id = user.totp_secret_id
        user.totp_enabled = False
        user.totp_secret_id = None
        user.totp_last_step = None
        await db.execute(delete(RecoveryCode).where(RecoveryCode.user_id == user.id))
        if secret_id is not None:
            await db.flush()
            await self.store.delete(db, secret_id)

    async def _new_recovery_codes(self, db: AsyncSession, user: User) -> list[str]:
        await db.execute(delete(RecoveryCode).where(RecoveryCode.user_id == user.id))
        codes = [tokens.new_recovery_code() for _ in range(RECOVERY_CODE_COUNT)]
        db.add_all(
            RecoveryCode(user_id=user.id, code_hash=tokens.hash_recovery_code(c)) for c in codes
        )
        await db.flush()
        return codes

    async def _use_recovery_code(self, db: AsyncSession, user: User, code: str) -> bool:
        if len(tokens.normalize_recovery_code(code)) != 12:
            return False
        result = await db.execute(
            update(RecoveryCode)
            .where(
                RecoveryCode.user_id == user.id,
                RecoveryCode.code_hash == tokens.hash_recovery_code(code),
                RecoveryCode.used_at.is_(None),
            )
            .values(used_at=clock.utcnow())
            .returning(RecoveryCode.id)
        )
        return result.first() is not None

    async def remaining_recovery_codes(self, db: AsyncSession, user_id: uuid.UUID) -> int:
        result = await db.execute(
            select(func.count())
            .select_from(RecoveryCode)
            .where(RecoveryCode.user_id == user_id, RecoveryCode.used_at.is_(None))
        )
        return int(result.scalar_one())


def is_locked(user: User, now: datetime | None = None) -> bool:
    return user.locked_until is not None and user.locked_until > (now or clock.utcnow())
