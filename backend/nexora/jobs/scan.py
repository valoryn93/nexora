"""Job „Netzwerkscan“."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text

from nexora.jobs.context import JobContext, JobFailed
from nexora.jobs.discovery import _RECONCILE_LOCK
from nexora.jobs.registry import JobSpec, register
from nexora.scan.scanner import ScanError, scan, validate_network, validate_ports
from nexora.services import scan as scan_service


class ScanPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    cidr: str = Field(max_length=50)
    ports: list[int] = Field(default_factory=list, max_length=100)


async def run(ctx: JobContext) -> dict[str, Any]:
    payload = ctx.payload
    if not isinstance(payload, ScanPayload):  # pragma: no cover - vom Worker geprüft
        raise JobFailed("Ungültige Parameter.")
    settings = ctx.settings
    try:
        network = validate_network(payload.cidr, allow_loopback=settings.discovery.allow_loopback)
        ports = validate_ports(payload.ports or None)
    except ScanError as exc:
        raise JobFailed(str(exc)) from None
    await ctx.log(f"Scan {network}: {network.num_addresses - 2} Adressen, Ports {ports}")

    async def progress(done: int, total: int) -> None:
        await ctx.progress(int(done * 100 / total))
        await ctx.check_cancelled()

    results = await scan(
        network,
        ports,
        port_timeout=settings.scan.port_timeout_seconds,
        concurrency=settings.scan.concurrency,
        progress=progress,
    )
    async with ctx.session_factory() as db:
        await db.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": _RECONCILE_LOCK})
        summary = await scan_service.apply_results(db, results)
        await db.commit()
    await ctx.log(
        f"{summary['alive']} erreichbare Geräte, davon {summary['known']} bekannte Assets, "
        f"{summary['new']} neu in den Netzwerk-Clients."
    )
    return summary | {"cidr": str(network)}


register(
    JobSpec(
        kind="scan.network",
        label="Netzwerkscan",
        handler=run,
        idempotent=True,
        max_attempts=1,
        payload_model=ScanPayload,
    )
)
