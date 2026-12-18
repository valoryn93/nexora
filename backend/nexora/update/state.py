"""Zustand der Update-Funktion: Token, letzte Prüfung, Auftrag und Status des Updaters."""

from __future__ import annotations

import json
import os
import re
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from nexora.core import clock
from nexora.core.config import UpdateSettings
from nexora.core.logging import redact_text
from nexora.db.models.app_setting import AppSetting
from nexora.services.secrets import SecretStore

TOKEN_PURPOSE = "update.github_token"  # noqa: S105 – Zweck, kein Geheimnis
TOKEN_KEY = "update.token_secret_id"  # noqa: S105 – Schlüsselname
LATEST_KEY = "update.latest"
REQUEST_FILE = "request.json"
STATUS_FILE = "status.json"
LOG_FILE = "update.log"
MAX_STATUS_BYTES = 64 * 1024
LOG_TAIL_LINES = 120
# Ein Lauf ohne Abschluss gilt nach dieser Zeit als abgebrochen (z. B. Neustart des LXC)
RUN_STALE_SECONDS = 2 * 3600
_ANSI = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")


async def _get(db: AsyncSession, key: str) -> Any:
    return (
        await db.execute(select(AppSetting.value).where(AppSetting.key == key))
    ).scalar_one_or_none()


async def _set(db: AsyncSession, key: str, value: Any) -> None:
    row = await db.get(AppSetting, key)
    if row is None:
        db.add(AppSetting(key=key, value=value))
    else:
        row.value = value
    await db.flush()


async def _delete(db: AsyncSession, key: str) -> None:
    row = await db.get(AppSetting, key)
    if row is not None:
        await db.delete(row)
        await db.flush()


# --------------------------------------------------------------------- Token


async def token_info(db: AsyncSession) -> dict[str, Any] | None:
    value = await _get(db, TOKEN_KEY)
    return value if isinstance(value, dict) and value.get("secret_id") else None


async def get_token(db: AsyncSession, store: SecretStore) -> str | None:
    info = await token_info(db)
    if info is None:
        return None
    try:
        return await store.read(db, uuid.UUID(info["secret_id"]), TOKEN_PURPOSE)
    except LookupError:
        return None


async def set_token(db: AsyncSession, store: SecretStore, token: str) -> None:
    await delete_token(db, store)
    secret = await store.create(db, TOKEN_PURPOSE, token)
    await _set(db, TOKEN_KEY, {"secret_id": str(secret.id), "set_at": clock.utcnow().isoformat()})


async def delete_token(db: AsyncSession, store: SecretStore) -> bool:
    info = await token_info(db)
    if info is None:
        return False
    await store.delete(db, uuid.UUID(info["secret_id"]))
    await _delete(db, TOKEN_KEY)
    return True


# --------------------------------------------------------------------- Prüfung


async def latest(db: AsyncSession) -> dict[str, Any]:
    value = await _get(db, LATEST_KEY)
    return value if isinstance(value, dict) else {}


async def save_check(
    db: AsyncSession, release: dict[str, Any] | None, error: str | None
) -> dict[str, Any]:
    """Speichert das Ergebnis einer Prüfung. Bei einem Fehler bleibt das zuletzt
    gefundene Release erhalten."""
    value = await latest(db)
    if release is not None:
        value["release"] = release
    value["checked_at"] = clock.utcnow().isoformat()
    value["error"] = error
    await _set(db, LATEST_KEY, value)
    return value


# --------------------------------------------------------------------- Auftrag und Status


def _read_json(path: Path) -> dict[str, Any] | None:
    try:
        # Nur reguläre Dateien, keine Verknüpfungen
        if path.is_symlink() or not path.is_file() or path.stat().st_size > MAX_STATUS_BYTES:
            return None
        data = json.loads(path.read_text("utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def write_request(settings: UpdateSettings, version: str, username: str) -> None:
    """Legt den Auftrag für den Root-Updater ab (atomar, nur für den Dienstbenutzer lesbar)."""
    directory = settings.request_dir
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    payload = {
        "version": version,
        "requested_by": username,
        "requested_at": clock.utcnow().isoformat(),
    }
    tmp = directory / f".{REQUEST_FILE}.{uuid.uuid4().hex}"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as out:
        json.dump(payload, out)
    tmp.replace(directory / REQUEST_FILE)


def request_pending(settings: UpdateSettings) -> bool:
    return (settings.request_dir / REQUEST_FILE).exists()


def run_status(settings: UpdateSettings) -> dict[str, Any] | None:
    status = _read_json(settings.state_dir / STATUS_FILE)
    if status is None:
        return None
    allowed = {
        "state",
        "version",
        "from_version",
        "step",
        "message",
        "requested_by",
        "started_at",
        "finished_at",
        "updated_at",
    }
    result = {k: v for k, v in status.items() if k in allowed}
    if result.get("state") == "running":
        try:
            updated = datetime.fromisoformat(str(result.get("updated_at")))
            if (clock.utcnow() - updated).total_seconds() > RUN_STALE_SECONDS:
                result["state"] = "failed"
                result["message"] = "Der Update-Lauf wurde nicht abgeschlossen (abgebrochen?)."
        except (ValueError, TypeError):
            pass
    return result


def run_active(settings: UpdateSettings) -> bool:
    status = run_status(settings)
    return request_pending(settings) or (status is not None and status.get("state") == "running")


def log_tail(settings: UpdateSettings, lines: int = LOG_TAIL_LINES) -> list[str]:
    path = settings.state_dir / LOG_FILE
    try:
        if path.is_symlink() or not path.is_file():
            return []
        with path.open("rb") as handle:
            handle.seek(0, os.SEEK_END)
            size = handle.tell()
            handle.seek(max(0, size - 64 * 1024))
            text = handle.read().decode("utf-8", errors="replace")
    except OSError:
        return []
    # Farbcodes der Shell-Skripte entfernen
    cleaned = [redact_text(_ANSI.sub("", line)) for line in text.splitlines()]
    return [line for line in cleaned if line.strip()][-lines:]
