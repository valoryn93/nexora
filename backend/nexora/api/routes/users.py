"""Benutzerverwaltung (nur Administratoren)."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Header, Response, status

from nexora.api.deps import AdminPrincipal, Auth, Client, Db
from nexora.api.schemas import (
    CreatedUserOut,
    TemporaryPasswordOut,
    UserCreateIn,
    UserOut,
    UserUpdateIn,
)
from nexora.core.errors import PreconditionRequired, ValidationFailed
from nexora.db.models import User
from nexora.services import users
from nexora.services.auth import is_locked

router = APIRouter(prefix="/users", tags=["users"])


def _out(user: User) -> UserOut:
    return UserOut.of(user, locked=is_locked(user))


def _parse_if_match(value: str | None) -> int:
    if value is None:
        raise PreconditionRequired("Header 'If-Match' mit der Version des Datensatzes fehlt.")
    cleaned = value.strip().removeprefix("W/").strip('"')
    if not cleaned.isdigit():
        raise ValidationFailed("Header 'If-Match' muss die Versionsnummer enthalten.")
    return int(cleaned)


@router.get("", response_model=list[UserOut])
async def list_users(_: AdminPrincipal, db: Db) -> list[UserOut]:
    return [_out(u) for u in await users.list_users(db)]


@router.post("", response_model=CreatedUserOut, status_code=status.HTTP_201_CREATED)
async def create_user(
    body: UserCreateIn, principal: AdminPrincipal, db: Db, client: Client
) -> CreatedUserOut:
    user, temp = await users.create_user(
        db,
        username=body.username,
        display_name=body.display_name,
        role=body.role,
        actor=principal.user,
        client=client,
    )
    await db.refresh(user)
    return CreatedUserOut(user=_out(user), temporary_password=temp)


@router.get("/{user_id}", response_model=UserOut)
async def get_user(user_id: uuid.UUID, _: AdminPrincipal, db: Db) -> UserOut:
    return _out(await users.get_user(db, user_id))


@router.patch("/{user_id}", response_model=UserOut)
async def update_user(
    user_id: uuid.UUID,
    body: UserUpdateIn,
    principal: AdminPrincipal,
    db: Db,
    auth: Auth,
    client: Client,
    response: Response,
    if_match: Annotated[str | None, Header()] = None,
) -> UserOut:
    expected = _parse_if_match(if_match)
    # Zeile sperren: Versionsprüfung und Änderung erfolgen atomar.
    user = await users.get_user(db, user_id, for_update=True)
    changes = body.model_dump(exclude_unset=True, exclude_none=True)
    updated = await users.update_user(
        db,
        auth,
        user,
        expected_version=expected,
        changes=changes,
        actor=principal.user,
        client=client,
    )
    await db.refresh(updated)
    response.headers["ETag"] = f'"{updated.version}"'
    return _out(updated)


@router.post("/{user_id}/reset-password", response_model=TemporaryPasswordOut)
async def reset_password(
    user_id: uuid.UUID, principal: AdminPrincipal, db: Db, auth: Auth, client: Client
) -> TemporaryPasswordOut:
    user = await users.get_user(db, user_id)
    temp = await users.reset_password(db, auth, user, actor=principal.user, client=client)
    return TemporaryPasswordOut(temporary_password=temp)


@router.post("/{user_id}/reset-totp", status_code=status.HTTP_204_NO_CONTENT)
async def reset_totp(
    user_id: uuid.UUID, principal: AdminPrincipal, db: Db, auth: Auth, client: Client
) -> Response:
    user = await users.get_user(db, user_id)
    await users.reset_totp(db, auth, user, actor=principal.user, client=client)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.delete("/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_user(
    user_id: uuid.UUID, principal: AdminPrincipal, db: Db, auth: Auth, client: Client
) -> Response:
    user = await users.get_user(db, user_id)
    await users.delete_user(db, auth, user, actor=principal.user, client=client)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
