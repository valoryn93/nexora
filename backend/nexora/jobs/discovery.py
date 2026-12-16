"""Job „Discovery ausführen“: Quelle abfragen und mit dem Bestand abgleichen."""

from __future__ import annotations

import uuid
from functools import lru_cache
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict
from sqlalchemy import text

from nexora.core import clock
from nexora.core.config import Settings
from nexora.db.models import DiscoverySource, RunStatus, SourceKind, TlsMode
from nexora.discovery import homeassistant, opnsense, pbs, pve
from nexora.discovery.http import (
    AddressNotAllowed,
    ApiClient,
    ApiError,
    CertificateMismatch,
    DiscoveryError,
)
from nexora.discovery.model import CollectionResult
from nexora.discovery.reconcile import Reconciler
from nexora.jobs.context import JobContext, JobFailed
from nexora.jobs.registry import JobSpec, register
from nexora.security.secretbox import SecretBox, load_master_key
from nexora.services.discovery import TOKEN_PURPOSE
from nexora.services.secrets import SecretStore

# Alle Abgleiche laufen nacheinander (Quellen können dieselben Assets betreffen).
_RECONCILE_LOCK = 0x4E58_4449_5343  # "NXDISC"


class DiscoveryPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source_id: uuid.UUID


@lru_cache(maxsize=4)
def _store(path: Path, enforce: bool) -> SecretStore:
    return SecretStore(SecretBox(load_master_key(path, enforce_permissions=enforce)))


def secret_store(settings: Settings) -> SecretStore:
    return _store(settings.security.master_key_file, settings.is_production)


async def _record(
    ctx: JobContext,
    source_id: uuid.UUID,
    status: RunStatus,
    message: str,
    summary: dict[str, Any] | None = None,
) -> None:
    async with ctx.session_factory() as db:
        source = await db.get(DiscoverySource, source_id, with_for_update=True)
        if source is not None:
            source.last_run_at = clock.utcnow()
            source.last_status = status
            source.last_message = message[:2000]
            if summary is not None:
                source.last_summary = summary
            await db.commit()


MODULES: dict[SourceKind, Any] = {
    SourceKind.PVE: pve,
    SourceKind.PBS: pbs,
    SourceKind.OPNSENSE: opnsense,
    SourceKind.HOMEASSISTANT: homeassistant,
}


async def _collect(ctx: JobContext, source: DiscoverySource, secret: str) -> CollectionResult:
    settings = ctx.settings.discovery
    module = MODULES[source.kind]
    client = ApiClient(
        source.base_url,
        default_port=module.DEFAULT_PORT,
        authorization=module.authorization_header(source.token_id, secret),
        fingerprint=source.tls_fingerprint if source.tls_mode == TlsMode.PINNED else None,
        timeout=settings.request_timeout_seconds,
        max_response_bytes=settings.max_response_bytes,
        allow_loopback=settings.allow_loopback,
        path_prefix=getattr(module, "PATH_PREFIX", "/api2/json/"),
        allow_http=source.tls_mode == TlsMode.NONE,
    )

    async def log(message: str, level: str) -> None:
        await ctx.log(message, level=level)

    collector: (
        pve.PveCollector
        | pbs.PbsCollector
        | opnsense.OpnsenseCollector
        | homeassistant.HomeAssistantCollector
    )
    if source.kind == SourceKind.PVE:
        collector = pve.PveCollector(client, log)
    elif source.kind == SourceKind.PBS:
        collector = pbs.PbsCollector(client, log)
    elif source.kind == SourceKind.OPNSENSE:
        collector = opnsense.OpnsenseCollector(client, log)
    else:
        collector = homeassistant.HomeAssistantCollector(client, log)
    return await collector.collect()


async def run_discovery(ctx: JobContext) -> dict[str, Any]:
    payload = ctx.payload
    if not isinstance(payload, DiscoveryPayload):  # pragma: no cover - vom Worker geprüft
        raise JobFailed("Ungültige Parameter.")
    store = secret_store(ctx.settings)
    async with ctx.session_factory() as db:
        source = await db.get(DiscoverySource, payload.source_id)
        if source is None:
            raise JobFailed("Die Quelle gibt es nicht mehr.")
        if not source.enabled:
            raise JobFailed(f"Die Quelle „{source.name}“ ist deaktiviert.")
        secret = await store.read(db, source.token_secret_id, TOKEN_PURPOSE)
        db.expunge(source)
    await ctx.log(f"Quelle „{source.name}“ ({source.kind.value}, {source.base_url})")

    try:
        result = await _collect(ctx, source, secret)
    except (CertificateMismatch, AddressNotAllowed) as exc:
        await _record(ctx, source.id, RunStatus.FAILED, str(exc))
        raise JobFailed(str(exc)) from None
    except ApiError as exc:
        await _record(ctx, source.id, RunStatus.FAILED, str(exc))
        if exc.status in (401, 403):
            raise JobFailed(str(exc)) from None
        raise
    except DiscoveryError as exc:
        await _record(ctx, source.id, RunStatus.FAILED, str(exc))
        raise
    await ctx.check_cancelled()

    async def log(message: str, level: str) -> None:
        await ctx.log(message, level=level)

    async with ctx.session_factory() as db:
        await db.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": _RECONCILE_LOCK})
        current = await db.get(DiscoverySource, source.id)
        if current is None:
            raise JobFailed("Die Quelle wurde während der Abfrage gelöscht.")
        summary = await Reconciler(db, log=log).run(current, result)
        status = RunStatus.SUCCEEDED if result.complete else RunStatus.PARTIAL
        parts = [
            f"{summary.created} neu angelegt",
            f"{summary.updated} aktualisiert",
            f"{summary.unchanged} unverändert",
            f"{summary.candidates_pending} zur Freigabe",
        ]
        if summary.missing:
            parts.append(f"{summary.missing} nicht mehr gefunden")
        if summary.recovered:
            parts.append(f"{summary.recovered} wieder gefunden")
        if result.backups is not None:
            parts.append(f"Sicherungsstand für {summary.backups} Gäste")
        if result.networks is not None:
            parts.append(f"{summary.networks_created} Netze neu")
        if result.clients is not None:
            parts.append(f"{summary.clients_unknown} unbekannte Netzwerk-Clients")
        message = ", ".join(parts) + "."
        if not result.complete:
            message += " Unvollständig: nichts als fehlend markiert."
        current.last_run_at = clock.utcnow()
        current.last_status = status
        current.last_message = message
        current.last_summary = summary.as_dict()
        await db.commit()
    await ctx.log(message, level="info" if result.complete else "warning")
    return summary.as_dict() | {"status": status.value}


register(
    JobSpec(
        kind="discovery.run",
        label="Discovery ausführen",
        handler=run_discovery,
        idempotent=True,
        max_attempts=3,
        payload_model=DiscoveryPayload,
        manual=False,
    )
)
