"""Benutzerverwaltung (nur für Admins)."""

from __future__ import annotations

import secrets
import string
import uuid
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from nexora.core import clock
from nexora.core.errors import ConflictError, NotFoundError, ValidationFailed, VersionConflict
from nexora.db.models import Role, User
from nexora.security import passwords
from nexora.services import audit
from nexora.services.auth import USERNAME_PATTERN, AuthService, ClientInfo, normalize_username

_TEMP_ALPHABET = string.ascii_letters + string.digits
TEMP_PASSWORD_LENGTH = 20
# Fester Schlüssel für pg_advisory_xact_lock ("NEXADMIN" als Zahl).
_ADMIN_LOCK_KEY = 0x4E4558_41444D494E % (2**63)


def generate_temporary_password() -> str:
    """Zufälliges Startpasswort (ca. 119 Bit), das beim ersten Login geändert werden muss."""
    while True:
        candidate = "".join(secrets.choice(_TEMP_ALPHABET) for _ in range(TEMP_PASSWORD_LENGTH))
        try:
            passwords.validate_password(candidate)
        except passwords.PasswordPolicyError:
            continue
        return candidate


async def get_user(db: AsyncSession, user_id: uuid.UUID, *, for_update: bool = False) -> User:
    user = await db.get(User, user_id, with_for_update=for_update)
    if user is None:
        raise NotFoundError("Benutzer nicht gefunden.")
    return user


async def list_users(db: AsyncSession) -> list[User]:
    return list((await db.execute(select(User).order_by(User.username))).scalars())


async def _ensure_other_admin(db: AsyncSession, user: User) -> None:
    """Verhindert, dass der letzte aktive Administrator entfernt wird.

    Eine transaktionsweite Advisory-Sperre serialisiert solche Prüfungen, damit zwei
    gleichzeitige Änderungen nicht beide bestehen und am Ende niemand übrig bleibt.
    Zeilensperren auf alle Admins würden sich hier gegenseitig blockieren (Deadlock).
    """
    if user.role != Role.ADMIN or not user.is_active:
        return
    await db.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": _ADMIN_LOCK_KEY})
    others = await db.execute(
        select(User.id).where(User.role == Role.ADMIN, User.is_active.is_(True), User.id != user.id)
    )
    if others.first() is None:
        raise ConflictError("Der letzte aktive Administrator kann nicht entfernt werden.")


async def create_user(
    db: AsyncSession,
    *,
    username: str,
    display_name: str,
    role: Role,
    actor: User | None,
    client: ClientInfo | None,
    can_reveal_secrets: bool = False,
) -> tuple[User, str]:
    name = normalize_username(username)
    if not USERNAME_PATTERN.fullmatch(name):
        raise ValidationFailed(
            "Benutzername: 2–63 Zeichen, Kleinbuchstaben, Ziffern, Punkt, Bindestrich, Unterstrich."
        )
    if not 1 <= len(display_name.strip()) <= 100:
        raise ValidationFailed("Der Anzeigename muss 1 bis 100 Zeichen lang sein.")
    temp_password = generate_temporary_password()
    user = User(
        username=name,
        display_name=display_name.strip(),
        role=role,
        password_hash=passwords.hash_password(temp_password),
        must_change_password=True,
        can_reveal_secrets=can_reveal_secrets,
    )
    db.add(user)
    try:
        await db.flush()
    except IntegrityError:
        await db.rollback()
        raise ConflictError("Der Benutzername ist bereits vergeben.") from None
    await audit.record(
        db,
        "user.created",
        actor=actor,
        actor_username=None if actor else "system",
        object_type="user",
        object_id=user.id,
        ip=client.ip if client else None,
        details={"username": user.username, "role": role.value},
    )
    return user, temp_password


async def update_user(
    db: AsyncSession,
    auth: AuthService,
    user: User,
    *,
    expected_version: int,
    changes: dict[str, Any],
    actor: User,
    client: ClientInfo,
) -> User:
    if user.version != expected_version:
        raise VersionConflict()
    changed: dict[str, Any] = {}
    if "username" in changes and changes["username"] != user.username:
        # Der Anmeldename ist eindeutig; Audit-Einträge behalten den damaligen Namen.
        changed["username"] = {"old": user.username, "new": changes["username"]}
        user.username = changes["username"]
    if "display_name" in changes and changes["display_name"] != user.display_name:
        changed["display_name"] = {"old": user.display_name, "new": changes["display_name"]}
        user.display_name = changes["display_name"]
    if "role" in changes and changes["role"] != user.role:
        if user.role == Role.ADMIN:
            await _ensure_other_admin(db, user)
        changed["role"] = {"old": user.role.value, "new": changes["role"].value}
        user.role = changes["role"]
    if "is_active" in changes and changes["is_active"] != user.is_active:
        if not changes["is_active"]:
            if user.id == actor.id:
                raise ConflictError("Das eigene Konto kann nicht deaktiviert werden.")
            await _ensure_other_admin(db, user)
            await auth.revoke_user_sessions(db, user.id)
        changed["is_active"] = {"old": user.is_active, "new": changes["is_active"]}
        user.is_active = changes["is_active"]
    if "can_reveal_secrets" in changes and changes["can_reveal_secrets"] != user.can_reveal_secrets:
        changed["can_reveal_secrets"] = {
            "old": user.can_reveal_secrets,
            "new": changes["can_reveal_secrets"],
        }
        user.can_reveal_secrets = changes["can_reveal_secrets"]
    if not changed:
        return user
    user.version += 1
    try:
        await db.flush()
    except IntegrityError:
        await db.rollback()
        raise ConflictError("Der Benutzername ist bereits vergeben.") from None
    await audit.record(
        db,
        "user.updated",
        actor=actor,
        object_type="user",
        object_id=user.id,
        ip=client.ip,
        details={"username": user.username, "changes": changed},
    )
    return user


async def reset_password(
    db: AsyncSession,
    auth: AuthService,
    user: User,
    *,
    actor: User | None,
    client: ClientInfo | None,
) -> str:
    temp_password = generate_temporary_password()
    user.password_hash = passwords.hash_password(temp_password)
    user.must_change_password = True
    user.password_changed_at = clock.utcnow()
    user.failed_logins = 0
    user.locked_until = None
    await auth.revoke_user_sessions(db, user.id)
    await audit.record(
        db,
        "user.password_reset",
        actor=actor,
        actor_username=None if actor else "system",
        object_type="user",
        object_id=user.id,
        ip=client.ip if client else None,
        details={"username": user.username},
    )
    return temp_password


async def reset_totp(
    db: AsyncSession, auth: AuthService, user: User, *, actor: User, client: ClientInfo
) -> None:
    await auth.clear_totp(db, user)
    await auth.revoke_user_sessions(db, user.id)
    await audit.record(
        db,
        "user.totp_reset",
        actor=actor,
        object_type="user",
        object_id=user.id,
        ip=client.ip,
        details={"username": user.username},
    )


async def delete_user(
    db: AsyncSession, auth: AuthService, user: User, *, actor: User, client: ClientInfo
) -> None:
    if user.id == actor.id:
        raise ConflictError("Das eigene Konto kann nicht gelöscht werden.")
    await _ensure_other_admin(db, user)
    username = user.username
    user_id = user.id
    await auth.clear_totp(db, user)
    await db.delete(user)
    await db.flush()
    await audit.record(
        db,
        "user.deleted",
        actor=actor,
        object_type="user",
        object_id=user_id,
        ip=client.ip,
        details={"username": username},
    )
