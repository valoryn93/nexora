"""Kommandozeile ``nexora-manage`` für Betrieb und Installation.

Befehle:
    serve         API-Server starten (von systemd aufgerufen)
    migrate       Datenbank auf den neuesten Stand bringen
    check-config  Konfiguration prüfen und (ohne Secrets) ausgeben
    status        Version, Datenbankrevision und Installations-ID anzeigen
    version       Version ausgeben
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import sys
from collections.abc import Callable, Sequence

from nexora import __version__
from nexora.core.config import ConfigError, Settings, load_settings
from nexora.core.logging import configure_logging, redact_text

logger = logging.getLogger("nexora.cli")

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_CONFIG = 2


def _cmd_version() -> int:
    print(__version__)
    return EXIT_OK


def _cmd_check_config(settings: Settings) -> int:
    data = settings.model_dump(mode="json")
    data["database"]["url"] = settings.database.masked_url()
    print(json.dumps(data, indent=2, ensure_ascii=False))
    return EXIT_OK


def _cmd_migrate(settings: Settings) -> int:
    from nexora.db import migrate

    before = migrate.current_revision(settings)
    migrate.upgrade(settings)
    after = migrate.current_revision(settings)
    logger.info("Migration abgeschlossen", extra={"from_revision": before, "to_revision": after})
    print(f"Datenbank auf Revision {after} (vorher: {before or 'leer'})")
    return EXIT_OK


def _cmd_status(settings: Settings) -> int:
    from sqlalchemy import select

    from nexora.db import migrate
    from nexora.db.models.app_setting import INSTALLATION_ID_KEY, AppSetting
    from nexora.db.session import create_engine

    revision = migrate.current_revision(settings)

    async def _installation_id() -> str | None:
        engine = create_engine(settings.database)
        try:
            async with engine.connect() as conn:
                result = await conn.execute(
                    select(AppSetting.value).where(AppSetting.key == INSTALLATION_ID_KEY)
                )
                value = result.scalar_one_or_none()
                return None if value is None else str(value)
        finally:
            await engine.dispose()

    installation_id = asyncio.run(_installation_id()) if revision else None
    print(
        json.dumps(
            {
                "version": __version__,
                "database_revision": revision,
                "installation_id": installation_id,
            },
            indent=2,
        )
    )
    return EXIT_OK


def _cmd_serve(settings: Settings) -> int:
    import uvicorn

    from nexora.api.app import create_app

    uvicorn.run(
        create_app(settings),
        host=settings.api.host,
        port=settings.api.port,
        proxy_headers=True,
        forwarded_allow_ips=settings.api.forwarded_allow_ips,
        server_header=False,
        date_header=True,
        log_config=None,  # Logging ist bereits konfiguriert (JSON + Redaktion)
        access_log=True,
    )
    return EXIT_OK


COMMANDS: dict[str, tuple[Callable[[Settings], int], str]] = {
    "serve": (_cmd_serve, "API-Server starten"),
    "migrate": (_cmd_migrate, "Datenbankmigrationen ausführen"),
    "check-config": (_cmd_check_config, "Konfiguration prüfen und ausgeben"),
    "status": (_cmd_status, "Version, Datenbankrevision und Installations-ID"),
}


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="nexora-manage", description="Nexora-Verwaltung")
    parser.add_argument("--version", action="version", version=__version__)
    sub = parser.add_subparsers(dest="command", required=True)
    for name, (_, help_text) in COMMANDS.items():
        sub.add_parser(name, help=help_text)
    sub.add_parser("version", help="Version ausgeben")
    args = parser.parse_args(argv)

    if args.command == "version":
        return _cmd_version()
    handler, _ = COMMANDS[args.command]

    try:
        settings = load_settings()
    except ConfigError as exc:
        print(f"Fehler: {exc}", file=sys.stderr)
        return EXIT_CONFIG

    configure_logging(settings.logging)
    try:
        return handler(settings)
    except KeyboardInterrupt:
        return EXIT_OK
    except Exception as exc:
        logger.exception("Befehl '%s' fehlgeschlagen", args.command)
        print(f"Fehler: {type(exc).__name__}: {redact_text(str(exc))}", file=sys.stderr)
        return EXIT_ERROR


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
