"""Dokumentation je Asset, Dienstverzeichnis und Zugangsreferenzen."""

from __future__ import annotations

import re
import uuid
from typing import Any
from urllib.parse import urlsplit

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from nexora.core.errors import (
    ConflictError,
    ForbiddenError,
    NotFoundError,
    ValidationFailed,
    VersionConflict,
)
from nexora.db.models import AccessRef, AccessSecret, Asset, AssetDoc, Service, User
from nexora.services import audit
from nexora.services.secrets import SecretStore

MAX_DOC_LENGTH = 200_000
URL_SCHEMES = ("http", "https", "ssh")
# Passwörter gehören in das verschlüsselte Passwortfeld der Zugänge. Offensichtliche
# Versuche, eines im Klartext (Notizen, Ablageort …) abzulegen, werden abgelehnt.
PASSWORD_PURPOSE = "access_ref.password"  # noqa: S105 - Zweck (AAD), kein Passwort
MAX_PASSWORD_LENGTH = 1000
_PASSWORD_HINT = re.compile(
    r"\b(pass(wort|word|wd)?|kennwort|pwd|pin|secret|geheimnis)\s*[:=]\s*\S", re.IGNORECASE
)


def check_url(value: str | None) -> str | None:
    if value is None or not value.strip():
        return None
    text = value.strip()
    parts = urlsplit(text)
    if parts.scheme not in URL_SCHEMES or not parts.netloc:
        raise ValidationFailed("Die Adresse muss mit http://, https:// oder ssh:// beginnen.")
    if parts.password:
        raise ValidationFailed("Die Adresse darf kein Passwort enthalten.")
    return text


async def _asset(db: AsyncSession, asset_id: uuid.UUID) -> Asset:
    asset = await db.get(Asset, asset_id)
    if asset is None:
        raise NotFoundError("Das Asset gibt es nicht.")
    return asset


# ------------------------------------------------------------------ Dokumentation


async def get_doc(db: AsyncSession, asset_id: uuid.UUID) -> AssetDoc | None:
    await _asset(db, asset_id)
    return await db.get(AssetDoc, asset_id)


async def save_doc(
    db: AsyncSession, asset_id: uuid.UUID, content: str, *, expected_version: int, actor: User
) -> AssetDoc:
    """Speichert den Text; ``expected_version`` 0 heißt „noch keine Doku vorhanden“."""
    await _asset(db, asset_id)
    if len(content) > MAX_DOC_LENGTH:
        raise ValidationFailed(f"Die Dokumentation ist länger als {MAX_DOC_LENGTH} Zeichen.")
    doc = await db.get(AssetDoc, asset_id, with_for_update=True)
    current = doc.version if doc else 0
    if current != expected_version:
        raise VersionConflict()
    if doc is None:
        doc = AssetDoc(asset_id=asset_id, content=content, updated_by=actor.id)
        db.add(doc)
    else:
        if doc.content == content:
            return doc
        doc.content = content
        doc.updated_by = actor.id
        doc.version += 1
    await db.flush()
    await audit.record(
        db,
        "asset.doc_saved",
        actor=actor,
        object_type="asset",
        object_id=asset_id,
        details={"length": len(content)},
    )
    await db.refresh(doc)
    return doc


# ------------------------------------------------------------------ Dienste


def _service_data(data: dict[str, Any]) -> dict[str, Any]:
    result = dict(data)
    if "url" in result:
        result["url"] = check_url(result["url"])
    return result


async def list_services(
    db: AsyncSession, asset_id: uuid.UUID | None = None
) -> list[tuple[Service, Asset]]:
    query = select(Service, Asset).join(Asset, Asset.id == Service.asset_id)
    if asset_id is not None:
        query = query.where(Service.asset_id == asset_id)
    rows = await db.execute(query.order_by(Asset.name, Service.name))
    return [(s, a) for s, a in rows.all()]


async def get_service(db: AsyncSession, service_id: uuid.UUID) -> Service:
    service = await db.get(Service, service_id, with_for_update=True)
    if service is None:
        raise NotFoundError("Den Dienst gibt es nicht.")
    return service


async def create_service(db: AsyncSession, data: dict[str, Any], actor: User) -> Service:
    await _asset(db, data["asset_id"])
    service = Service(**_service_data(data))
    db.add(service)
    try:
        async with db.begin_nested():
            await db.flush()
    except IntegrityError:
        raise ConflictError(
            "Auf diesem Asset gibt es schon einen Dienst mit diesem Namen."
        ) from None
    await audit.record(
        db,
        "service.created",
        actor=actor,
        object_type="service",
        object_id=service.id,
        details={"name": service.name, "asset_id": str(service.asset_id)},
    )
    await db.refresh(service)
    return service


async def update_service(
    db: AsyncSession, service: Service, data: dict[str, Any], *, expected_version: int, actor: User
) -> Service:
    if service.version != expected_version:
        raise VersionConflict()
    changed = []
    for key, value in _service_data(data).items():
        if getattr(service, key) != value:
            setattr(service, key, value)
            changed.append(key)
    if changed:
        service.version += 1
        try:
            async with db.begin_nested():
                await db.flush()
        except IntegrityError:
            raise ConflictError(
                "Auf diesem Asset gibt es schon einen Dienst mit diesem Namen."
            ) from None
        await audit.record(
            db,
            "service.updated",
            actor=actor,
            object_type="service",
            object_id=service.id,
            details={"fields": changed},
        )
        await db.refresh(service)
    return service


async def delete_service(db: AsyncSession, service: Service, actor: User) -> None:
    await audit.record(
        db,
        "service.deleted",
        actor=actor,
        object_type="service",
        object_id=service.id,
        details={"name": service.name},
    )
    await db.delete(service)
    await db.flush()


# ------------------------------------------------------------------ Zugangsreferenzen


def _access_data(data: dict[str, Any]) -> dict[str, Any]:
    result = {k: v for k, v in data.items() if k not in ("password", "remove_password")}
    if "url" in result:
        result["url"] = check_url(result["url"])
    for key in ("notes", "username", "storage_location", "name"):
        value = result.get(key)
        if value and _PASSWORD_HINT.search(value):
            raise ValidationFailed(
                "Passwörter bitte nur im Feld „Passwort“ eintragen – dort werden sie "
                "verschlüsselt gespeichert, in Notizen und anderen Feldern stünden sie im Klartext."
            )
    return result


async def list_access(
    db: AsyncSession, asset_id: uuid.UUID | None = None
) -> list[tuple[AccessRef, Asset | None]]:
    query = select(AccessRef, Asset).outerjoin(Asset, Asset.id == AccessRef.asset_id)
    if asset_id is not None:
        query = query.where(AccessRef.asset_id == asset_id)
    rows = await db.execute(query.order_by(AccessRef.name))
    return [(r, a) for r, a in rows.all()]


async def get_access(db: AsyncSession, ref_id: uuid.UUID) -> AccessRef:
    ref = await db.get(AccessRef, ref_id, with_for_update=True)
    if ref is None:
        raise NotFoundError("Die Zugangsreferenz gibt es nicht.")
    return ref


def _check_password(password: str) -> None:
    if not 1 <= len(password) <= MAX_PASSWORD_LENGTH:
        raise ValidationFailed(f"Das Passwort muss 1 bis {MAX_PASSWORD_LENGTH} Zeichen lang sein.")


async def create_access(
    db: AsyncSession, data: dict[str, Any], actor: User, store: SecretStore
) -> AccessRef:
    if data.get("asset_id") is not None:
        await _asset(db, data["asset_id"])
    ref = AccessRef(**_access_data(data))
    password = data.get("password")
    if password:
        _check_password(password)
        ref.password_secret_id = (await store.create(db, PASSWORD_PURPOSE, password)).id
    db.add(ref)
    await db.flush()
    await audit.record(
        db,
        "access_ref.created",
        actor=actor,
        object_type="access_ref",
        object_id=ref.id,
        details={"name": ref.name, "password": bool(password)},
    )
    await db.refresh(ref)
    return ref


async def update_access(
    db: AsyncSession,
    ref: AccessRef,
    data: dict[str, Any],
    *,
    expected_version: int,
    actor: User,
    store: SecretStore,
) -> AccessRef:
    if ref.version != expected_version:
        raise VersionConflict()
    if data.get("asset_id") is not None:
        await _asset(db, data["asset_id"])
    changed = []
    for key, value in _access_data(data).items():
        if getattr(ref, key) != value:
            setattr(ref, key, value)
            changed.append(key)
    password = data.get("password")
    if password or data.get("remove_password"):
        if password:
            _check_password(password)
        old = ref.password_secret_id
        ref.password_secret_id = (
            (await store.create(db, PASSWORD_PURPOSE, password)).id if password else None
        )
        if old is not None:
            await db.flush()
            await store.delete(db, old)
        if old is not None or password:
            changed.append("password")
    if changed:
        ref.version += 1
        await db.flush()
        await audit.record(
            db,
            "access_ref.updated",
            actor=actor,
            object_type="access_ref",
            object_id=ref.id,
            details={"fields": changed},
        )
        await db.refresh(ref)
    return ref


async def delete_access(db: AsyncSession, ref: AccessRef, actor: User, store: SecretStore) -> None:
    await audit.record(
        db,
        "access_ref.deleted",
        actor=actor,
        object_type="access_ref",
        object_id=ref.id,
        details={"name": ref.name},
    )
    secret_ids = [e.secret_id for e in await list_extra_secrets(db, ref.id)]
    if ref.password_secret_id is not None:
        secret_ids.append(ref.password_secret_id)
    await db.delete(ref)
    await db.flush()
    for secret_id in secret_ids:
        await store.delete(db, secret_id)


MAX_COPY_TARGETS = 200


async def copy_access(
    db: AsyncSession,
    ref: AccessRef,
    asset_ids: list[uuid.UUID],
    actor: User,
    store: SecretStore,
) -> list[AccessRef]:
    """Legt denselben Zugang bei weiteren Assets an. Ein hinterlegtes Passwort wird je Kopie
    neu verschlüsselt gespeichert; es verlässt dabei den Server nicht."""
    targets = [a for a in dict.fromkeys(asset_ids) if a != ref.asset_id]
    if not targets:
        raise ValidationFailed("Bitte mindestens ein anderes Asset auswählen.")
    if len(targets) > MAX_COPY_TARGETS:
        raise ValidationFailed(f"Höchstens {MAX_COPY_TARGETS} Assets auf einmal.")
    for asset_id in targets:
        await _asset(db, asset_id)
    password = (
        await store.read(db, ref.password_secret_id, PASSWORD_PURPOSE)
        if ref.password_secret_id
        else None
    )
    extras = [
        (e.label, await store.read(db, e.secret_id, EXTRA_PURPOSE))
        for e in await list_extra_secrets(db, ref.id)
    ]
    created: list[AccessRef] = []
    for asset_id in targets:
        copy = AccessRef(
            asset_id=asset_id,
            name=ref.name,
            category=ref.category,
            username=ref.username,
            url=ref.url,
            storage_location=ref.storage_location,
            notes=ref.notes,
        )
        if password is not None:
            copy.password_secret_id = (await store.create(db, PASSWORD_PURPOSE, password)).id
        db.add(copy)
        created.append(copy)
    await db.flush()
    for copy in created:
        for label, value in extras:
            secret = await store.create(db, EXTRA_PURPOSE, value)
            db.add(AccessSecret(access_id=copy.id, label=label, secret_id=secret.id))
    await db.flush()
    await audit.record(
        db,
        "access_ref.copied",
        actor=actor,
        object_type="access_ref",
        object_id=ref.id,
        details={
            "name": ref.name,
            "targets": [str(a) for a in targets],
            "password": password is not None,
            "extra_secrets": len(extras),
        },
    )
    return created


async def reveal_password(db: AsyncSession, ref: AccessRef, actor: User, store: SecretStore) -> str:
    """Gibt das Passwort für die Zwischenablage heraus – nur mit dem Recht des Benutzers;
    jeder Abruf steht im Audit-Log (ohne den Wert)."""
    if not actor.can_reveal_secrets:
        raise ForbiddenError("Dir fehlt das Recht, Passwörter abzurufen.")
    if ref.password_secret_id is None:
        raise NotFoundError("Für diesen Zugang ist kein Passwort hinterlegt.")
    password = await store.read(db, ref.password_secret_id, PASSWORD_PURPOSE)
    await audit.record(
        db,
        "access_ref.password_revealed",
        actor=actor,
        object_type="access_ref",
        object_id=ref.id,
        details={"name": ref.name},
    )
    return password


# ------------------------------------------------------------------ Weitere Geheimnisse

EXTRA_PURPOSE = "access_ref.extra"
MAX_EXTRA_SECRETS = 10


async def list_extra_secrets(db: AsyncSession, access_id: uuid.UUID) -> list[AccessSecret]:
    rows = await db.execute(
        select(AccessSecret)
        .where(AccessSecret.access_id == access_id)
        .order_by(AccessSecret.created_at, AccessSecret.label)
    )
    return list(rows.scalars())


async def extra_labels(
    db: AsyncSession, access_ids: list[uuid.UUID]
) -> dict[uuid.UUID, list[tuple[uuid.UUID, str]]]:
    result: dict[uuid.UUID, list[tuple[uuid.UUID, str]]] = {i: [] for i in access_ids}
    if not access_ids:
        return result
    rows = await db.execute(
        select(AccessSecret.access_id, AccessSecret.id, AccessSecret.label)
        .where(AccessSecret.access_id.in_(access_ids))
        .order_by(AccessSecret.created_at, AccessSecret.label)
    )
    for access_id, secret_id, label in rows.all():
        result[access_id].append((secret_id, label))
    return result


async def add_extra_secret(
    db: AsyncSession, ref: AccessRef, label: str, value: str, actor: User, store: SecretStore
) -> AccessSecret:
    existing = await list_extra_secrets(db, ref.id)
    if len(existing) >= MAX_EXTRA_SECRETS:
        raise ValidationFailed(f"Höchstens {MAX_EXTRA_SECRETS} weitere Geheimnisse je Zugang.")
    if any(e.label.lower() == label.lower() for e in existing):
        raise ConflictError(f"„{label}“ gibt es bei diesem Zugang schon.")
    if _PASSWORD_HINT.search(label):
        raise ValidationFailed("Die Bezeichnung darf keinen Wert enthalten.")
    _check_password(value)
    secret = await store.create(db, EXTRA_PURPOSE, value)
    entry = AccessSecret(access_id=ref.id, label=label, secret_id=secret.id)
    db.add(entry)
    ref.version += 1
    await db.flush()
    await audit.record(
        db,
        "access_ref.secret_added",
        actor=actor,
        object_type="access_ref",
        object_id=ref.id,
        details={"name": ref.name, "label": label},
    )
    return entry


async def _extra(db: AsyncSession, ref: AccessRef, secret_id: uuid.UUID) -> AccessSecret:
    entry = await db.get(AccessSecret, secret_id)
    if entry is None or entry.access_id != ref.id:
        raise NotFoundError("Dieses Geheimnis gibt es bei dem Zugang nicht.")
    return entry


async def delete_extra_secret(
    db: AsyncSession, ref: AccessRef, secret_id: uuid.UUID, actor: User, store: SecretStore
) -> None:
    entry = await _extra(db, ref, secret_id)
    label = entry.label
    await store.delete(db, entry.secret_id)  # Zeile folgt per CASCADE
    await db.flush()
    db.expunge(entry)
    ref.version += 1
    await db.flush()
    await audit.record(
        db,
        "access_ref.secret_removed",
        actor=actor,
        object_type="access_ref",
        object_id=ref.id,
        details={"name": ref.name, "label": label},
    )


async def reveal_extra_secret(
    db: AsyncSession, ref: AccessRef, secret_id: uuid.UUID, actor: User, store: SecretStore
) -> str:
    if not actor.can_reveal_secrets:
        raise ForbiddenError("Dir fehlt das Recht, Passwörter abzurufen.")
    entry = await _extra(db, ref, secret_id)
    value = await store.read(db, entry.secret_id, EXTRA_PURPOSE)
    await audit.record(
        db,
        "access_ref.secret_revealed",
        actor=actor,
        object_type="access_ref",
        object_id=ref.id,
        details={"name": ref.name, "label": entry.label},
    )
    return value
