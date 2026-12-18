"""Prüft, ob auf GitHub eine neue Nexora-Version bereitsteht (täglich und auf Knopfdruck)."""

from __future__ import annotations

from typing import Any

from nexora import __version__
from nexora.jobs.context import JobContext
from nexora.jobs.discovery import secret_store
from nexora.jobs.registry import JobSpec, register
from nexora.update import state
from nexora.update.github import GitHubClient, UpdateError, is_newer


async def check(ctx: JobContext) -> dict[str, Any]:
    settings = ctx.settings.update
    async with ctx.session_factory() as db:
        token = await state.get_token(db, secret_store(ctx.settings))
    client = GitHubClient(settings.repository, token, timeout=settings.timeout_seconds)
    try:
        release = await client.latest()
    except UpdateError as exc:
        # Ergebnis festhalten; die Oberfläche zeigt den Grund an
        async with ctx.session_factory() as db:
            await state.save_check(db, None, str(exc))
            await db.commit()
        await ctx.log(f"Prüfung auf Updates fehlgeschlagen: {exc}", level="warning")
        return {"error": str(exc)}
    async with ctx.session_factory() as db:
        await state.save_check(db, release.as_dict(), None)
        await db.commit()
    newer = is_newer(release.version, __version__)
    if newer and not release.installable:
        await ctx.log(
            f"Version {release.version} ist veröffentlicht, das Installationspaket fehlt noch."
        )
    elif newer:
        await ctx.log(f"Version {release.version} ist verfügbar (installiert: {__version__}).")
    else:
        await ctx.log(f"Nexora ist aktuell ({__version__}).")
    return {"latest": release.version, "update_available": newer}


register(
    JobSpec(
        kind="update.check",
        label="Auf Updates prüfen",
        handler=check,
        idempotent=True,
        max_attempts=1,
        manual=True,
    )
)
