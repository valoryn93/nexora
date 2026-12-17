"""Jobs der SNMP-Discovery: alle Geräte einreihen und ein Gerät abfragen."""

from __future__ import annotations

import uuid
from typing import Any

from pydantic import BaseModel, ConfigDict
from sqlalchemy import text

from nexora.core import clock
from nexora.db.models import Asset, SnmpProfile, SnmpTarget
from nexora.jobs.context import JobContext, JobFailed
from nexora.jobs.discovery import _RECONCILE_LOCK, secret_store
from nexora.jobs.registry import JobSpec, register
from nexora.services import snmp as snmp_service
from nexora.snmp.client import SnmpClient, SnmpError
from nexora.snmp.collector import SnmpCollector


class CollectPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    asset_id: uuid.UUID


async def _status(ctx: JobContext, asset_id: uuid.UUID, status: str, message: str) -> None:
    async with ctx.session_factory() as db:
        target = await db.get(SnmpTarget, asset_id, with_for_update=True)
        if target is not None:
            target.last_run_at = clock.utcnow()
            target.last_status = status
            target.last_message = message[:2000]
            await db.commit()


async def collect(ctx: JobContext) -> dict[str, Any]:
    payload = ctx.payload
    if not isinstance(payload, CollectPayload):  # pragma: no cover - vom Worker geprüft
        raise JobFailed("Ungültige Parameter.")
    store = secret_store(ctx.settings)
    async with ctx.session_factory() as db:
        target = await db.get(SnmpTarget, payload.asset_id)
        asset = await db.get(Asset, payload.asset_id)
        if target is None or asset is None:
            raise JobFailed("Für dieses Asset ist SNMP nicht (mehr) eingerichtet.")
        if not target.enabled:
            raise JobFailed(f"SNMP ist für „{asset.name}“ ausgeschaltet.")
        profile = await db.get(SnmpProfile, target.profile_id)
        if profile is None:  # pragma: no cover - Fremdschlüssel verhindert das
            raise JobFailed("Das SNMP-Profil fehlt.")
        credentials = await snmp_service.credentials(db, profile, store)
        address = (
            str(target.address).split("/")[0]
            if target.address is not None
            else await snmp_service.primary_address(db, asset.id)
        )
        port, read_fdb, name = target.port, target.read_fdb, asset.name
    if address is None:
        message = "Keine Adresse: Asset hat keine primäre IP und am Ziel ist keine hinterlegt."
        await _status(ctx, payload.asset_id, "failed", message)
        raise JobFailed(message)
    await ctx.log(f"SNMP v{credentials.version} {name} ({address}:{port})")

    async def log(message: str, level: str) -> None:
        await ctx.log(message, level=level)

    try:
        client = SnmpClient(
            address,
            port,
            credentials,
            timeout=ctx.settings.snmp.timeout_seconds,
            retries=ctx.settings.snmp.retries,
            allow_loopback=ctx.settings.discovery.allow_loopback,
        )
    except SnmpError as exc:
        await _status(ctx, payload.asset_id, "failed", str(exc))
        raise JobFailed(str(exc)) from None
    except ValueError as exc:
        await _status(ctx, payload.asset_id, "failed", str(exc))
        raise JobFailed(str(exc)) from None
    try:
        result = await SnmpCollector(client, log, read_fdb=read_fdb).collect()
    except SnmpError as exc:
        await _status(ctx, payload.asset_id, "failed", str(exc))
        if "abgelehnt" in str(exc):
            raise JobFailed(str(exc)) from None
        raise
    finally:
        client.close()
    await ctx.check_cancelled()

    async with ctx.session_factory() as db:
        await db.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": _RECONCILE_LOCK})
        asset = await db.get(Asset, payload.asset_id, with_for_update=True)
        target = await db.get(SnmpTarget, payload.asset_id, with_for_update=True)
        if asset is None or target is None:
            raise JobFailed("Das Asset wurde während der Abfrage gelöscht.")
        applied = await snmp_service.apply_result(db, asset, result)
        lldp = sum(1 for link in result.links if link.kind == "lldp")
        message = (
            f"{len(result.interfaces)} Schnittstellen, {lldp} LLDP-Nachbarn, "
            f"{applied['links'] - lldp} Endgeräte an Ports ({applied['links_resolved']} "
            "Verbindungen einem Asset zugeordnet)."
        )
        if result.warnings:
            message += " Hinweise: " + " ".join(result.warnings)
        status = "succeeded" if result.complete else "partial"
        target.last_run_at = clock.utcnow()
        target.last_status = status
        target.last_message = message[:2000]
        # Antwortet das Gerät, gilt es als erreichbar (Statusampel).
        asset.last_seen_at = target.last_run_at
        await db.commit()
    await ctx.log(message)
    return {"status": status} | applied


async def dispatch(ctx: JobContext) -> dict[str, Any]:
    async with ctx.session_factory() as db:
        created = await snmp_service.enqueue_all(db, None)
        await db.commit()
    await ctx.log(f"{created} SNMP-Abfragen eingereiht.")
    return {"enqueued": created}


register(
    JobSpec(
        kind="snmp.collect",
        label="SNMP-Abfrage",
        handler=collect,
        idempotent=True,
        max_attempts=3,
        payload_model=CollectPayload,
    )
)
register(
    JobSpec(
        kind="snmp.dispatch",
        label="SNMP-Abfrage aller Geräte",
        handler=dispatch,
        idempotent=True,
        manual=True,
    )
)
