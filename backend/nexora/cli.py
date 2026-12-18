"""Kommandozeile ``nexora-manage`` für Betrieb und Installation.

Befehle:
    serve           API-Server starten (von systemd aufgerufen)
    worker          Job-Worker mit Scheduler starten (von systemd aufgerufen)
    migrate         Datenbank auf den neuesten Stand bringen
    check-config    Konfiguration prüfen und (ohne Secrets) ausgeben
    status          Version, Datenbankrevision und Installations-ID anzeigen
    create-admin    Administrator mit Startpasswort anlegen
    reset-password  Startpasswort für einen Benutzer setzen (Notfallzugang)
    snmp-test       SNMP-Verbindung zu einem Gerät prüfen (Diagnose)
    self-update     Update-Auftrag der Oberfläche ausführen (root, nexora-update.service)
    update-token    GitHub-Token für den Updater ausgeben (nur für nexora-update.service)
    version         Version ausgeben
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import sys
from collections.abc import Awaitable, Callable, Sequence

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from nexora import __version__
from nexora.core.config import ConfigError, Settings, load_settings
from nexora.core.logging import configure_logging, redact_text

logger = logging.getLogger("nexora.cli")

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_CONFIG = 2


class CliError(Exception):
    """Erwarteter Fehler mit verständlicher Meldung (ohne Traceback)."""


def _with_db[T](settings: Settings, work: Callable[[AsyncSession], Awaitable[T]]) -> T:
    from nexora.db.session import create_engine

    async def _run() -> T:
        engine = create_engine(settings.database)
        try:
            factory = async_sessionmaker(engine, expire_on_commit=False)
            async with factory() as db:
                result = await work(db)
                await db.commit()
                return result
        finally:
            await engine.dispose()

    return asyncio.run(_run())


def _cmd_check_config(settings: Settings, _: argparse.Namespace) -> int:
    data = settings.model_dump(mode="json")
    data["database"]["url"] = settings.database.masked_url()
    print(json.dumps(data, indent=2, ensure_ascii=False))
    return EXIT_OK


def _cmd_migrate(settings: Settings, _: argparse.Namespace) -> int:
    from nexora.db import migrate

    before = migrate.current_revision(settings)
    migrate.upgrade(settings)
    after = migrate.current_revision(settings)
    logger.info("Migration abgeschlossen", extra={"from_revision": before, "to_revision": after})
    print(f"Datenbank auf Revision {after} (vorher: {before or 'leer'})")
    return EXIT_OK


def _cmd_status(settings: Settings, _: argparse.Namespace) -> int:
    from sqlalchemy import select

    from nexora.db import migrate
    from nexora.db.models.app_setting import INSTALLATION_ID_KEY, AppSetting

    revision = migrate.current_revision(settings)

    async def _installation_id(db: AsyncSession) -> str | None:
        value = (
            await db.execute(select(AppSetting.value).where(AppSetting.key == INSTALLATION_ID_KEY))
        ).scalar_one_or_none()
        return None if value is None else str(value)

    installation_id = _with_db(settings, _installation_id) if revision else None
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


def _cmd_check_secrets(settings: Settings, _: argparse.Namespace) -> int:
    """Prüft, ob der Master-Schlüssel alle gespeicherten Geheimnisse entschlüsselt
    (z. B. nach einer Wiederherstellung)."""
    from sqlalchemy import select

    from nexora.db.models import Secret
    from nexora.jobs.discovery import secret_store

    try:
        store = secret_store(settings)
    except Exception as exc:
        raise CliError(f"Master-Schlüssel nicht lesbar: {exc}") from None

    async def _check(db: AsyncSession) -> tuple[int, int]:
        ok = failed = 0
        for secret in (await db.execute(select(Secret))).scalars():
            try:
                await store.read(db, secret.id, secret.purpose)
            except Exception:
                failed += 1
            else:
                ok += 1
        return ok, failed

    ok, failed = _with_db(settings, _check)
    if failed:
        print(
            f"{failed} von {ok + failed} Geheimnissen lassen sich nicht entschlüsseln – "
            "der Master-Schlüssel passt nicht zur Datenbank.",
            file=sys.stderr,
        )
        return EXIT_ERROR
    print(f"Master-Schlüssel passt: {ok} Geheimnis(se) lesbar.")
    return EXIT_OK


def _cmd_create_admin(settings: Settings, args: argparse.Namespace) -> int:
    from sqlalchemy import func, select

    from nexora.db.models import Role, User
    from nexora.services import users

    async def _create(db: AsyncSession) -> tuple[str, str] | None:
        count = (await db.execute(select(func.count()).select_from(User))).scalar_one()
        if count:
            if args.if_no_users:
                return None
            if not args.force:
                raise CliError(
                    "Es gibt bereits Benutzer. Mit --force trotzdem einen Admin anlegen."
                )
        user, temp = await users.create_user(
            db,
            username=args.username,
            display_name=args.display_name or args.username,
            role=Role.ADMIN,
            actor=None,
            client=None,
        )
        return user.username, temp

    result = _with_db(settings, _create)
    if result is None:
        print("Es gibt bereits Benutzer; es wurde kein Administrator angelegt.")
        return EXIT_OK
    username, temp = result
    print(f"Administrator angelegt: {username}")
    print(f"Startpasswort (einmalig, bei der ersten Anmeldung zu ändern): {temp}")
    return EXIT_OK


def _cmd_reset_password(settings: Settings, args: argparse.Namespace) -> int:
    from sqlalchemy import select

    from nexora.db.models import User
    from nexora.security.secretbox import SecretBox, load_master_key
    from nexora.services import users
    from nexora.services.auth import AuthService, normalize_username
    from nexora.services.secrets import SecretStore

    master_key = load_master_key(
        settings.security.master_key_file, enforce_permissions=settings.is_production
    )
    auth = AuthService(settings.security, SecretStore(SecretBox(master_key)))

    async def _reset(db: AsyncSession) -> str:
        name = normalize_username(args.username)
        user = (await db.execute(select(User).where(User.username == name))).scalar_one_or_none()
        if user is None:
            raise CliError(f"Benutzer '{name}' nicht gefunden.")
        temp = await users.reset_password(db, auth, user, actor=None, client=None)
        if args.disable_totp:
            await auth.clear_totp(db, user)
        return temp

    temp = _with_db(settings, _reset)
    print(f"Neues Startpasswort für {args.username} (bei der Anmeldung zu ändern): {temp}")
    if args.disable_totp:
        print("Die Zwei-Faktor-Anmeldung wurde deaktiviert.")
    return EXIT_OK


def _cmd_snmp_test(settings: Settings, args: argparse.Namespace) -> int:
    """Fragt sysName/sysDescr ab und zeigt die Originalmeldung von pysnmp.

    Mit ``--community`` werden v1 und v2c nacheinander versucht, mit ``--profile``
    die Zugangsdaten eines gespeicherten Profils (bei v1/v2c ebenfalls beide Versionen).
    """
    from dataclasses import replace

    from sqlalchemy import select

    from nexora.db.models import SnmpProfile
    from nexora.security.secretbox import SecretBox, load_master_key
    from nexora.services import snmp as snmp_service
    from nexora.services.secrets import SecretStore
    from nexora.snmp.client import Credentials, SnmpClient, SnmpError
    from nexora.snmp.collector import identify

    if bool(args.profile) == bool(args.community):
        raise CliError("Entweder --profile NAME oder --community WERT angeben.")
    if args.community:
        base = Credentials(version="2c", community=args.community)
    else:
        master_key = load_master_key(
            settings.security.master_key_file, enforce_permissions=settings.is_production
        )
        store = SecretStore(SecretBox(master_key))

        async def _load(db: AsyncSession) -> Credentials:
            profile = (
                await db.execute(select(SnmpProfile).where(SnmpProfile.name == args.profile))
            ).scalar_one_or_none()
            if profile is None:
                raise CliError(f"SNMP-Profil '{args.profile}' nicht gefunden.")
            return await snmp_service.credentials(db, profile, store)

        base = _with_db(settings, _load)
    attempts = (
        [replace(base, version="1"), replace(base, version="2c")]
        if base.version in ("1", "2c")
        else [base]
    )

    async def _probe(credentials: Credentials) -> str:
        client = SnmpClient(
            args.address,
            args.port,
            credentials,
            timeout=settings.snmp.timeout_seconds,
            retries=settings.snmp.retries,
            allow_loopback=settings.discovery.allow_loopback,
        )
        try:
            info = await identify(client)
            return f"OK – sysName: {info['sys_name']!r}, sysDescr: {info['sys_descr']!r}"
        except SnmpError as exc:
            return f"FEHLER – {exc.raw or exc}"
        finally:
            client.close()

    success = False
    print(f"SNMP-Test {args.address}:{args.port} (Zeitlimit {settings.snmp.timeout_seconds} s)")
    for credentials in attempts:
        try:
            result = asyncio.run(_probe(credentials))
        except (SnmpError, ValueError) as exc:
            result = f"FEHLER – {exc}"
        success |= result.startswith("OK")
        print(f"  SNMP v{credentials.version}: {result}")
    if not success:
        print(
            "Keine Version hat geantwortet. Prüfen: SNMP am Gerät aktiv, Community bzw. "
            "v3-Benutzer und Verfahren, Zugriffsliste am Gerät (Adresse von Nexora), "
            "Firewall-Regel für UDP 161 vom Nexora-LXC zum Gerät."
        )
    return EXIT_OK if success else EXIT_ERROR


def _cmd_serve(settings: Settings, _: argparse.Namespace) -> int:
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


def _cmd_worker(settings: Settings, _: argparse.Namespace) -> int:
    from nexora.jobs.worker import run_worker

    asyncio.run(run_worker(settings))
    return EXIT_OK


def _cmd_update_token(settings: Settings, _: argparse.Namespace) -> int:
    """Gibt den Token auf stdout aus – nur für den Root-Updater (Aufruf über den Wrapper)."""
    from nexora.jobs.discovery import secret_store
    from nexora.update import state

    store = secret_store(settings)

    async def _read(db: AsyncSession) -> str | None:
        return await state.get_token(db, store)

    token = _with_db(settings, _read)
    if token:
        sys.stdout.write(token + "\n")
    return EXIT_OK


def _cmd_self_update(settings: Settings, _: argparse.Namespace) -> int:
    from nexora.update.apply import main as apply_main
    from nexora.update.github import UpdateError

    try:
        return apply_main(settings.update)
    except UpdateError as exc:
        raise CliError(str(exc)) from None


Handler = Callable[[Settings, argparse.Namespace], int]


def _build_parser() -> tuple[argparse.ArgumentParser, dict[str, Handler]]:
    parser = argparse.ArgumentParser(prog="nexora-manage", description="Nexora-Verwaltung")
    parser.add_argument("--version", action="version", version=__version__)
    sub = parser.add_subparsers(dest="command", required=True)
    handlers: dict[str, Handler] = {}

    def add(name: str, handler: Handler, help_text: str) -> argparse.ArgumentParser:
        handlers[name] = handler
        return sub.add_parser(name, help=help_text)

    add("serve", _cmd_serve, "API-Server starten")
    add("worker", _cmd_worker, "Job-Worker mit Scheduler starten")
    add("migrate", _cmd_migrate, "Datenbankmigrationen ausführen")
    add("check-config", _cmd_check_config, "Konfiguration prüfen und ausgeben")
    add("status", _cmd_status, "Version, Datenbankrevision und Installations-ID")
    add("check-secrets", _cmd_check_secrets, "Prüfen, ob der Master-Schlüssel zur Datenbank passt")

    p = add("create-admin", _cmd_create_admin, "Administrator mit Startpasswort anlegen")
    p.add_argument("--username", default="admin")
    p.add_argument("--display-name", default=None)
    group = p.add_mutually_exclusive_group()
    group.add_argument(
        "--if-no-users", action="store_true", help="nichts tun, wenn bereits Benutzer existieren"
    )
    group.add_argument(
        "--force", action="store_true", help="auch anlegen, wenn bereits Benutzer existieren"
    )

    p = add("reset-password", _cmd_reset_password, "Startpasswort setzen (Notfallzugang)")
    p.add_argument("username")
    p.add_argument(
        "--disable-totp",
        action="store_true",
        help="zusätzlich die Zwei-Faktor-Anmeldung deaktivieren",
    )

    p = add("snmp-test", _cmd_snmp_test, "SNMP-Verbindung zu einem Gerät prüfen")
    p.add_argument("address", help="IP-Adresse des Geräts")
    p.add_argument("--port", type=int, default=161)
    source = p.add_mutually_exclusive_group()
    source.add_argument("--profile", help="Name eines gespeicherten SNMP-Profils")
    source.add_argument("--community", help="Community für v1/v2c (wird nicht gespeichert)")

    add("self-update", _cmd_self_update, "Update-Auftrag ausführen (root, systemd)")
    add("update-token", _cmd_update_token, "GitHub-Token für den Updater ausgeben (intern)")

    sub.add_parser("version", help="Version ausgeben")
    return parser, handlers


def main(argv: Sequence[str] | None = None) -> int:
    parser, handlers = _build_parser()
    args = parser.parse_args(argv)
    if args.command == "version":
        print(__version__)
        return EXIT_OK

    try:
        settings = load_settings()
    except ConfigError as exc:
        print(f"Fehler: {exc}", file=sys.stderr)
        return EXIT_CONFIG

    configure_logging(settings.logging)
    try:
        return handlers[args.command](settings, args)
    except KeyboardInterrupt:
        return EXIT_OK
    except CliError as exc:
        print(f"Fehler: {exc}", file=sys.stderr)
        return EXIT_ERROR
    except Exception as exc:
        logger.exception("Befehl '%s' fehlgeschlagen", args.command)
        print(f"Fehler: {type(exc).__name__}: {redact_text(str(exc))}", file=sys.stderr)
        return EXIT_ERROR


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
