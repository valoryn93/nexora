"""Ein- und Ausgabeschemata der API. Unbekannte Felder werden abgelehnt."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    StringConstraints,
    model_validator,
)

from nexora.db.models import AuditEvent, AuthSession, Role, User
from nexora.security.passwords import MAX_LENGTH


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=False)


def _normalize_username(value: object) -> object:
    return value.strip().lower() if isinstance(value, str) else value


Username = Annotated[
    str,
    BeforeValidator(_normalize_username),
    StringConstraints(pattern=r"^[a-z0-9][a-z0-9._-]{1,62}$"),
]
DisplayName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
PasswordInput = Annotated[str, StringConstraints(min_length=1, max_length=MAX_LENGTH)]
CodeInput = Annotated[str, StringConstraints(strip_whitespace=True, min_length=6, max_length=32)]


# --------------------------------------------------------------------------- Ausgabe


class UserOut(BaseModel):
    id: uuid.UUID
    username: str
    display_name: str
    role: Role
    is_active: bool
    must_change_password: bool
    totp_enabled: bool
    can_reveal_secrets: bool
    locked: bool
    last_login_at: datetime | None
    created_at: datetime
    version: int

    @classmethod
    def of(cls, user: User, *, locked: bool) -> UserOut:
        return cls(
            id=user.id,
            username=user.username,
            display_name=user.display_name,
            role=user.role,
            is_active=user.is_active,
            must_change_password=user.must_change_password,
            totp_enabled=user.totp_enabled,
            can_reveal_secrets=user.can_reveal_secrets,
            locked=locked,
            last_login_at=user.last_login_at,
            created_at=user.created_at,
            version=user.version,
        )


class MeOut(BaseModel):
    id: uuid.UUID
    username: str
    display_name: str
    role: Role
    must_change_password: bool
    totp_enabled: bool
    can_reveal_secrets: bool = False


class LoginOut(BaseModel):
    status: Literal["ok", "totp_required"]
    user: MeOut | None = None


class MfaOut(BaseModel):
    status: Literal["ok"] = "ok"
    user: MeOut
    remaining_recovery_codes: int | None = None


class SessionOut(BaseModel):
    id: uuid.UUID
    created_at: datetime
    last_seen_at: datetime
    expires_at: datetime
    ip: str | None
    user_agent: str | None
    current: bool

    @classmethod
    def of(cls, session: AuthSession, *, current: bool) -> SessionOut:
        return cls(
            id=session.id,
            created_at=session.created_at,
            last_seen_at=session.last_seen_at,
            expires_at=session.expires_at,
            ip=str(session.ip) if session.ip is not None else None,
            user_agent=session.user_agent,
            current=current,
        )


class TotpSetupOut(BaseModel):
    secret: str
    uri: str
    qr_data_uri: str


class RecoveryCodesOut(BaseModel):
    recovery_codes: list[str]


class CreatedUserOut(BaseModel):
    user: UserOut
    temporary_password: str


class TemporaryPasswordOut(BaseModel):
    temporary_password: str


class AuditEventOut(BaseModel):
    id: int
    occurred_at: datetime
    user_id: uuid.UUID | None
    username: str | None
    action: str
    object_type: str | None
    object_id: str | None
    ip: str | None
    details: dict[str, Any]

    @classmethod
    def of(cls, event: AuditEvent) -> AuditEventOut:
        return cls(
            id=event.id,
            occurred_at=event.occurred_at,
            user_id=event.user_id,
            username=event.username,
            action=event.action,
            object_type=event.object_type,
            object_id=event.object_id,
            ip=str(event.ip) if event.ip is not None else None,
            details=event.details,
        )


class AuditPage(BaseModel):
    items: list[AuditEventOut]
    next_cursor: int | None


# -------------------------------------------------------------------------- Eingabe


class LoginIn(Input):
    username: Annotated[str, StringConstraints(min_length=1, max_length=200)]
    password: PasswordInput


class MfaIn(Input):
    code: CodeInput | None = None
    recovery_code: CodeInput | None = None

    @model_validator(mode="after")
    def _exactly_one(self) -> MfaIn:
        if (self.code is None) == (self.recovery_code is None):
            raise ValueError("Genau eines von 'code' oder 'recovery_code' angeben")
        return self


class PasswordChangeIn(Input):
    current_password: PasswordInput
    new_password: PasswordInput


class PasswordConfirmIn(Input):
    password: PasswordInput


class TotpConfirmIn(Input):
    code: CodeInput


class TotpProtectedIn(Input):
    password: PasswordInput
    code: CodeInput


class UserCreateIn(Input):
    username: Username
    display_name: DisplayName
    role: Role
    can_reveal_secrets: bool = False


class UserUpdateIn(Input):
    username: Username | None = None
    display_name: DisplayName | None = None
    role: Role | None = None
    is_active: bool | None = None
    can_reveal_secrets: bool | None = None


class AuditQuery(Input):
    limit: int = Field(default=50, ge=1, le=200)
    before_id: int | None = Field(default=None, ge=1)
    action: Annotated[str, StringConstraints(max_length=80, pattern=r"^[a-z_.]+$")] | None = None
    user_id: uuid.UUID | None = None
