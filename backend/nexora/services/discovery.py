"""Discovery-Quellen verwalten und die Freigabeliste bearbeiten."""

from __future__ import annotations

import re
import uuid
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from nexora.core.errors import ConflictError, NotFoundError, ValidationFailed, VersionConflict
from nexora.db.models import (
    Asset,
    CandidateStatus,
    DiscoveryCandidate,
    DiscoverySource,
    Job,
    JobSchedule,
    SourceKind,
    TlsMode,
    User,
)
from nexora.discovery import homeassistant, opnsense, pbs, pve
from nexora.discovery.http import normalize_fingerprint, parse_base_url
from nexora.discovery.model import Observation
from nexora.discovery.reconcile import Reconciler
from nexora.jobs import queue
from nexora.services import audit
from nexora.services.secrets import SecretStore

TOKEN_PURPOSE = "discovery_token"  # noqa: S105 - Verwendungszweck, kein Geheimnis
JOB_KIND = "discovery.run"
# user@realm!tokenname (PVE und PBS)
_TOKEN_ID_RE = re.compile(
    r"^[A-Za-z0-9._-]{1,64}@[A-Za-z0-9._-]{1,32}![A-Za-z][A-Za-z0-9._-]{1,63}$"
)
# PVE: UUID; PBS: ebenfalls UUID. Großzügig, aber ohne Steuer- und Trennzeichen.
_TOKEN_SECRET_RE = re.compile(r"^[A-Za-z0-9-]{16,128}$")
# OPNsense: API-Key und -Secret sind Base64-artige Zeichenketten
_OPN_KEY_RE = re.compile(r"^[A-Za-z0-9+/=]{20,200}$")
# Home Assistant: frei wählbare Bezeichnung und Long-Lived Access Token (JWT)
_HA_LABEL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 ._-]{0,99}$")
_HA_TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+$")


def default_port(kind: SourceKind) -> int:
    return {
        SourceKind.PVE: pve.DEFAULT_PORT,
        SourceKind.PBS: pbs.DEFAULT_PORT,
        SourceKind.OPNSENSE: opnsense.DEFAULT_PORT,
        SourceKind.HOMEASSISTANT: homeassistant.DEFAULT_PORT,
    }[kind]


def schedule_name(source_id: uuid.UUID) -> str:
    return f"discovery:{source_id}"


def dedupe_key(source_id: uuid.UUID) -> str:
    # Gleicher Schlüssel wie der Zeitplan: manuelle und geplante Läufe schließen sich aus.
    return f"schedule:{schedule_name(source_id)}"


def validate_settings(data: dict[str, Any], kind: SourceKind) -> dict[str, Any]:
    """Prüft und normalisiert Adresse, Token-ID und TLS-Angaben."""
    result = dict(data)
    if "base_url" in result:
        try:
            endpoint = parse_base_url(
                result["base_url"], default_port(kind), allow_http=kind == SourceKind.HOMEASSISTANT
            )
        except ValueError as exc:
            raise ValidationFailed(str(exc)) from None
        result["base_url"] = endpoint.url
        if not endpoint.tls:
            result["tls_mode"] = TlsMode.NONE
            result["tls_fingerprint"] = None
        elif result.get("tls_mode") == TlsMode.NONE:
            result["tls_mode"] = TlsMode.SYSTEM_CA
    elif result.get("tls_mode") == TlsMode.NONE:
        raise ValidationFailed("„Ohne Verschlüsselung“ ergibt sich nur aus einer http://-Adresse.")
    id_re, secret_re = {
        SourceKind.OPNSENSE: (_OPN_KEY_RE, _OPN_KEY_RE),
        SourceKind.HOMEASSISTANT: (_HA_LABEL_RE, _HA_TOKEN_RE),
    }.get(kind, (_TOKEN_ID_RE, _TOKEN_SECRET_RE))
    if "token_id" in result and not id_re.match(result["token_id"] or ""):
        raise ValidationFailed(
            {
                SourceKind.OPNSENSE: "Der API-Key hat ein ungültiges Format.",
                SourceKind.HOMEASSISTANT: "Die Bezeichnung des Tokens ist ungültig.",
            }.get(
                kind,
                "Die Token-ID hat das Format benutzer@realm!tokenname, z. B. nexora@pve!discovery.",
            )
        )
    if result.get("token_secret") is not None and not secret_re.match(result["token_secret"]):
        raise ValidationFailed("Das Token-Geheimnis hat ein ungültiges Format.")
    if result.get("tls_fingerprint"):
        try:
            result["tls_fingerprint"] = normalize_fingerprint(result["tls_fingerprint"])
        except ValueError as exc:
            raise ValidationFailed(str(exc)) from None
    interval = result.get("interval_minutes")
    if interval is not None and interval != 0 and not 5 <= interval <= 10080:
        raise ValidationFailed("Das Intervall liegt zwischen 5 und 10080 Minuten (0 = manuell).")
    return result


def _check_tls(source: DiscoverySource) -> None:
    # TLS-Modus folgt der Adresse: http:// heißt unverschlüsselt, https:// nie „none“
    if source.base_url.startswith("http://"):
        source.tls_mode = TlsMode.NONE
        source.tls_fingerprint = None
    elif source.tls_mode == TlsMode.NONE:
        source.tls_mode = TlsMode.SYSTEM_CA
    if source.tls_mode == TlsMode.PINNED and not source.tls_fingerprint:
        raise ValidationFailed(
            "Für ein festgelegtes Zertifikat ist der bestätigte Fingerabdruck nötig."
        )


async def sync_schedule(db: AsyncSession, source: DiscoverySource) -> None:
    interval = source.interval_minutes * 60
    enabled = source.enabled and interval > 0
    stmt = insert(JobSchedule).values(
        name=schedule_name(source.id),
        kind=JOB_KIND,
        payload={"source_id": str(source.id)},
        interval_seconds=max(interval, 300),
        enabled=enabled,
    )
    await db.execute(
        stmt.on_conflict_do_update(
            index_elements=[JobSchedule.name],
            set_={
                "interval_seconds": stmt.excluded.interval_seconds,
                "enabled": stmt.excluded.enabled,
                "payload": stmt.excluded.payload,
            },
        )
    )


# ------------------------------------------------------------------ Quellen


async def list_sources(db: AsyncSession) -> list[DiscoverySource]:
    return list(
        (await db.execute(select(DiscoverySource).order_by(DiscoverySource.name))).scalars()
    )


async def get_source(
    db: AsyncSession, source_id: uuid.UUID, *, for_update: bool = False
) -> DiscoverySource:
    source = await db.get(DiscoverySource, source_id, with_for_update=for_update)
    if source is None:
        raise NotFoundError("Die Quelle gibt es nicht.")
    return source


async def _name_free(db: AsyncSession, name: str, exclude: uuid.UUID | None = None) -> None:
    query = select(DiscoverySource.id).where(DiscoverySource.name == name)
    if exclude is not None:
        query = query.where(DiscoverySource.id != exclude)
    if (await db.execute(query)).first() is not None:
        raise ConflictError(f"Eine Quelle mit dem Namen „{name}“ gibt es schon.")


async def create_source(
    db: AsyncSession,
    data: dict[str, Any],
    store: SecretStore,
    actor: User,
    ip: str | None = None,
) -> DiscoverySource:
    kind = SourceKind(data["kind"])
    data = validate_settings(data, kind)
    await _name_free(db, data["name"])
    secret_value = data.pop("token_secret")
    if not secret_value:
        raise ValidationFailed("Das Token-Geheimnis fehlt.")
    secret = await store.create(db, TOKEN_PURPOSE, secret_value)
    source = DiscoverySource(**data, token_secret_id=secret.id)
    if source.tls_mode == TlsMode.SYSTEM_CA:
        source.tls_fingerprint = None
    _check_tls(source)
    db.add(source)
    await db.flush()
    await sync_schedule(db, source)
    await audit.record(
        db,
        "discovery.source_created",
        actor=actor,
        object_type="discovery_source",
        object_id=source.id,
        ip=ip,
        details={
            "name": source.name,
            "kind": kind.value,
            "base_url": source.base_url,
            "token_id": source.token_id,
            "tls_mode": source.tls_mode.value,
            "tls_fingerprint": source.tls_fingerprint,
        },
    )
    await db.refresh(source)
    return source


async def update_source(
    db: AsyncSession,
    source: DiscoverySource,
    data: dict[str, Any],
    store: SecretStore,
    *,
    expected_version: int,
    actor: User,
    ip: str | None = None,
) -> DiscoverySource:
    if source.version != expected_version:
        raise VersionConflict()
    data = validate_settings(data, source.kind)
    if "name" in data:
        await _name_free(db, data["name"], exclude=source.id)
    changed: list[str] = []
    secret_value = data.pop("token_secret", None)
    if secret_value:
        old_secret = source.token_secret_id
        secret = await store.create(db, TOKEN_PURPOSE, secret_value)
        source.token_secret_id = secret.id
        await db.flush()
        await store.delete(db, old_secret)
        changed.append("token_secret")
    for key, value in data.items():
        if getattr(source, key) != value:
            setattr(source, key, value)
            changed.append(key)
    if source.tls_mode == TlsMode.SYSTEM_CA and source.tls_fingerprint is not None:
        source.tls_fingerprint = None
        changed.append("tls_fingerprint")
    _check_tls(source)
    if changed:
        source.version += 1
        await db.flush()
        await sync_schedule(db, source)
        await audit.record(
            db,
            "discovery.source_updated",
            actor=actor,
            object_type="discovery_source",
            object_id=source.id,
            ip=ip,
            details={
                "changed": sorted(set(changed)),
                **{
                    k: getattr(source, k)
                    for k in ("base_url", "token_id", "tls_fingerprint")
                    if k in changed
                },
            },
        )
    await db.refresh(source)
    return source


async def delete_source(
    db: AsyncSession,
    source: DiscoverySource,
    store: SecretStore,
    actor: User,
    ip: str | None = None,
) -> None:
    """Entfernt die Quelle. Gefundene Assets und ihre Schlüssel bleiben erhalten."""
    await db.execute(delete(JobSchedule).where(JobSchedule.name == schedule_name(source.id)))
    secret_id = source.token_secret_id
    await audit.record(
        db,
        "discovery.source_deleted",
        actor=actor,
        object_type="discovery_source",
        object_id=source.id,
        ip=ip,
        details={"name": source.name},
    )
    await db.delete(source)
    await db.flush()
    await store.delete(db, secret_id)


async def run_now(db: AsyncSession, source: DiscoverySource, actor: User) -> Job:
    if not source.enabled:
        raise ValidationFailed("Die Quelle ist deaktiviert.")
    job = await queue.enqueue(
        db,
        JOB_KIND,
        {"source_id": str(source.id)},
        created_by=actor.id,
        dedupe_key=dedupe_key(source.id),
        priority=-10,
    )
    if job is None:
        raise ConflictError("Für diese Quelle läuft bereits eine Abfrage.")
    return job


async def run_all(db: AsyncSession, actor: User) -> tuple[list[Job], int]:
    """Alle aktiven Quellen abfragen; laufende Abfragen werden übersprungen."""
    started: list[Job] = []
    skipped = 0
    for source in await list_sources(db):
        if not source.enabled:
            continue
        job = await queue.enqueue(
            db,
            JOB_KIND,
            {"source_id": str(source.id)},
            created_by=actor.id,
            dedupe_key=dedupe_key(source.id),
            priority=-10,
        )
        if job is None:
            skipped += 1
        else:
            started.append(job)
    return started, skipped


# ------------------------------------------------------------------ Freigabeliste


async def list_candidates(
    db: AsyncSession, status: CandidateStatus | None = None
) -> list[tuple[DiscoveryCandidate, str, Asset | None]]:
    query = (
        select(DiscoveryCandidate, DiscoverySource.name, Asset)
        .join(DiscoverySource, DiscoverySource.id == DiscoveryCandidate.source_id)
        .outerjoin(Asset, Asset.id == DiscoveryCandidate.suggested_asset_id)
        .order_by(DiscoveryCandidate.asset_type, DiscoveryCandidate.name)
    )
    if status is not None:
        query = query.where(DiscoveryCandidate.status == status)
    return [(c, n, a) for c, n, a in (await db.execute(query)).all()]


async def get_candidate(db: AsyncSession, candidate_id: uuid.UUID) -> DiscoveryCandidate:
    candidate = (
        await db.execute(
            select(DiscoveryCandidate)
            .where(DiscoveryCandidate.id == candidate_id)
            .with_for_update()
        )
    ).scalar_one_or_none()
    if candidate is None:
        raise NotFoundError("Den Fund gibt es nicht (mehr).")
    return candidate


async def accept(db: AsyncSession, candidate: DiscoveryCandidate, actor: User) -> Asset:
    obs = Observation.model_validate(candidate.observation)
    reconciler = Reconciler(db, actor=actor)
    if obs.external_key in await reconciler.external_keys():
        raise ConflictError("Dieser Fund ist bereits einem Asset zugeordnet.")
    asset = await reconciler.create_from(obs)
    await db.delete(candidate)
    await db.flush()
    await db.refresh(asset)
    return asset


async def link(
    db: AsyncSession, candidate: DiscoveryCandidate, asset_id: uuid.UUID, actor: User
) -> Asset:
    asset = await db.get(Asset, asset_id, with_for_update=True)
    if asset is None:
        raise ValidationFailed("Das Asset gibt es nicht.")
    obs = Observation.model_validate(candidate.observation)
    reconciler = Reconciler(db, actor=actor)
    keys = await reconciler.external_keys()
    if obs.external_key in keys:
        raise ConflictError("Dieser Fund ist bereits einem Asset zugeordnet.")
    prefix = ":".join(obs.external_key.split(":")[:2]) + ":"
    if any(k.startswith(prefix) and v == asset.id for k, v in keys.items()):
        raise ConflictError("Dem Asset ist bereits ein anderer Fund derselben Quelle zugeordnet.")
    await reconciler.link(asset, obs)
    await db.delete(candidate)
    await db.flush()
    await db.refresh(asset)
    return asset


_ACCEPT_ORDER = {"pve_node": 0, "pbs": 1}


async def bulk(
    db: AsyncSession, candidate_ids: list[uuid.UUID], action: str, actor: User
) -> list[dict[str, Any]]:
    """Mehrere Funde auf einmal übernehmen oder ignorieren.

    Knoten werden zuerst übernommen, damit ihre Gäste gleich untergeordnet werden.
    Jeder Fund läuft in einem eigenen Sicherungspunkt: ein Fehler betrifft nur ihn.
    """
    rows = list(
        (
            await db.execute(
                select(DiscoveryCandidate)
                .where(DiscoveryCandidate.id.in_(candidate_ids))
                .with_for_update()
            )
        ).scalars()
    )
    found = {c.id for c in rows}
    results: list[dict[str, Any]] = [
        {"id": cid, "ok": False, "error": "Den Fund gibt es nicht (mehr)."}
        for cid in candidate_ids
        if cid not in found
    ]
    rows.sort(key=lambda c: (_ACCEPT_ORDER.get(c.asset_type, 2), c.name))
    for candidate in rows:
        entry: dict[str, Any] = {"id": candidate.id, "name": candidate.name}
        try:
            async with db.begin_nested():
                if action == "accept":
                    asset = await accept(db, candidate, actor)
                    entry["asset_id"] = asset.id
                else:
                    await set_ignored(db, candidate, True)
            entry["ok"] = True
        except (ConflictError, ValidationFailed, NotFoundError) as exc:
            entry.update(ok=False, error=exc.detail)
        results.append(entry)
    return results


async def set_ignored(
    db: AsyncSession, candidate: DiscoveryCandidate, ignored: bool
) -> DiscoveryCandidate:
    candidate.status = CandidateStatus.IGNORED if ignored else CandidateStatus.PENDING
    await db.flush()
    return candidate
