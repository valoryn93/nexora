"""Jobs der SSH-Discovery: alle Ziele einreihen und ein Ziel abfragen."""

from __future__ import annotations

import uuid
from typing import Any

from pydantic import BaseModel, ConfigDict
from sqlalchemy import text

from nexora.core import clock
from nexora.db.models import Asset, SshIdentity, SshTarget
from nexora.jobs.context import JobContext, JobFailed
from nexora.jobs.discovery import _RECONCILE_LOCK, secret_store
from nexora.jobs.registry import JobSpec, register
from nexora.services import ssh as ssh_service
from nexora.ssh.client import (
    AuthenticationFailed,
    HostKeyChanged,
    SshError,
    connect,
    fetch_host_key,
)
from nexora.ssh.collector import SshCollector


class CollectPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    asset_id: uuid.UUID


async def _status(
    ctx: JobContext,
    asset_id: uuid.UUID,
    status: str,
    message: str,
    *,
    pending: tuple[str, str] | None = None,
) -> None:
    async with ctx.session_factory() as db:
        target = await db.get(SshTarget, asset_id, with_for_update=True)
        if target is None:
            return
        target.last_run_at = clock.utcnow()
        target.last_status = status
        target.last_message = message[:2000]
        if pending is not None:
            target.pending_host_key, target.pending_fingerprint = pending
        await db.commit()


async def collect(ctx: JobContext) -> dict[str, Any]:
    payload = ctx.payload
    if not isinstance(payload, CollectPayload):  # pragma: no cover - vom Worker geprüft
        raise JobFailed("Ungültige Parameter.")
    settings = ctx.settings
    store = secret_store(settings)
    async with ctx.session_factory() as db:
        target = await db.get(SshTarget, payload.asset_id)
        asset = await db.get(Asset, payload.asset_id)
        if target is None or asset is None:
            raise JobFailed("Für dieses Asset ist SSH nicht (mehr) eingerichtet.")
        if not target.enabled:
            raise JobFailed(f"SSH ist für „{asset.name}“ ausgeschaltet.")
        identity = await db.get(SshIdentity, 1)
        if identity is None:
            raise JobFailed("Nexora hat noch keinen SSH-Schlüssel. Bitte unter SSH erzeugen.")
        private_key = await store.read(db, identity.secret_id, ssh_service.KEY_PURPOSE)
        address = (
            str(target.address)
            if target.address is not None
            else await ssh_service.primary_address(db, asset.id)
        )
        port, username = target.port, target.username
        host_key, pending_fp = target.host_key, target.pending_fingerprint
        name = asset.name
    allow_loopback = settings.discovery.allow_loopback
    if address is None:
        message = "Keine Adresse: Asset hat keine primäre IP und am Ziel ist keine hinterlegt."
        await _status(ctx, payload.asset_id, "failed", message)
        raise JobFailed(message)
    await ctx.log(f"SSH-Abfrage {name} ({username}@{address}:{port})")

    if host_key is None:
        try:
            key = await fetch_host_key(
                address,
                port,
                limit=settings.ssh.connect_timeout_seconds,
                allow_loopback=allow_loopback,
            )
        except SshError as exc:
            await _status(ctx, payload.asset_id, "failed", str(exc))
            raise
        message = (
            f"Hostkey bestätigen: {key.fingerprint}. Vergleiche ihn mit der Ausgabe des "
            "Setup-Skripts oder von ssh-keygen -lf auf dem System."
        )
        await _status(
            ctx, payload.asset_id, "hostkey", message, pending=(key.public_key, key.fingerprint)
        )
        if pending_fp != key.fingerprint:
            await ctx.log(
                f"Neuer Hostkey wartet auf Bestätigung: {key.fingerprint}", level="warning"
            )
        return {"status": "hostkey", "fingerprint": key.fingerprint}

    try:
        conn, session = await connect(
            address,
            port,
            username=username,
            private_key=private_key,
            host_key=host_key,
            connect_timeout=settings.ssh.connect_timeout_seconds,
            command_timeout=settings.ssh.command_timeout_seconds,
            output_limit=settings.ssh.max_output_bytes,
            allow_loopback=allow_loopback,
        )
    except HostKeyChanged as exc:
        pending = None
        if exc.fingerprint:
            try:
                key = await fetch_host_key(
                    address,
                    port,
                    limit=settings.ssh.connect_timeout_seconds,
                    allow_loopback=allow_loopback,
                )
                pending = (key.public_key, key.fingerprint)
            except SshError:
                pending = None
        await _status(ctx, payload.asset_id, "hostkey", str(exc), pending=pending)
        raise JobFailed(str(exc)) from None
    except AuthenticationFailed as exc:
        await _status(ctx, payload.asset_id, "failed", str(exc))
        raise JobFailed(str(exc)) from None
    except SshError as exc:
        await _status(ctx, payload.asset_id, "failed", str(exc))
        raise

    async def log(message: str, level: str) -> None:
        await ctx.log(message, level=level)

    try:
        async with conn:
            result = await SshCollector(session, log).collect()
    except SshError as exc:
        await _status(ctx, payload.asset_id, "failed", str(exc))
        raise
    await ctx.check_cancelled()

    async with ctx.session_factory() as db:
        await db.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": _RECONCILE_LOCK})
        asset = await db.get(Asset, payload.asset_id, with_for_update=True)
        target = await db.get(SshTarget, payload.asset_id, with_for_update=True)
        if asset is None or target is None:
            raise JobFailed("Das Asset wurde während der Abfrage gelöscht.")
        applied = await ssh_service.apply_result(db, asset, result)
        facts = result.facts
        parts = [str(facts.get("system.os_name") or "System")]
        if result.packages is not None:
            parts.append(
                f"{facts.get('system.packages_count', 0)} Pakete, "
                f"{facts.get('system.upgradable_count', 0)} Updates "
                f"({facts.get('system.security_updates', 0)} Sicherheit)"
            )
        parts.append(f"{len(facts.get('system.services', []))} Dienste")
        if "docker.containers" in facts:
            parts.append(f"{len(facts['docker.containers'])} Container")
        message = ", ".join(parts) + "."
        if result.warnings:
            message += " Hinweise: " + " ".join(result.warnings)
        status = "succeeded" if result.complete else "partial"
        target.last_run_at = clock.utcnow()
        target.last_status = status
        target.last_message = message[:2000]
        # Antwortet das System, gilt es als erreichbar (Statusampel).
        asset.last_seen_at = target.last_run_at
        await db.commit()
    await ctx.log(message)
    return {"status": status, "changed": applied["changed"], "packages": applied["packages"]}


async def dispatch(ctx: JobContext) -> dict[str, Any]:
    async with ctx.session_factory() as db:
        created = await ssh_service.enqueue_all(db, None)
        await db.commit()
    await ctx.log(f"{created} SSH-Abfragen eingereiht.")
    return {"enqueued": created}


register(
    JobSpec(
        kind="ssh.collect",
        label="SSH-Abfrage",
        handler=collect,
        idempotent=True,
        max_attempts=3,
        payload_model=CollectPayload,
    )
)
register(
    JobSpec(
        kind="ssh.dispatch",
        label="SSH-Abfrage aller Ziele",
        handler=dispatch,
        idempotent=True,
        manual=True,
    )
)
