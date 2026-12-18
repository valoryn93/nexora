"""Root-Updater: führt einen Update-Auftrag der Web-Oberfläche aus.

Gestartet von ``nexora-update.service`` (über ``nexora-update.path``), sobald die API
einen Auftrag ablegt. Aus dem Auftrag wird nur die Versionsnummer übernommen. Der
Updater holt das Release selbst aus dem Repository der Konfigurationsdatei, prüft
Prüfsummen und Archivinhalt und startet dann ``update.sh`` des neuen Pakets – das
sichert vorher und setzt bei einem Fehler automatisch zurück.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import logging
import os
import shutil
import stat
import subprocess
import tarfile
import uuid
from collections.abc import Callable
from pathlib import Path, PurePosixPath
from typing import Any

from nexora import __version__
from nexora.core import clock
from nexora.core.config import UpdateSettings
from nexora.update import state
from nexora.update.github import TOKEN_RE, GitHubClient, UpdateError, is_newer, parse_version

logger = logging.getLogger("nexora.update")

MAX_REQUEST_BYTES = 4096
# Obergrenzen beim Entpacken (Schutz vor gepackten Riesendateien)
MAX_UNPACKED_BYTES = 2 * 1024 * 1024 * 1024
MAX_MEMBERS = 20_000


class _Run:
    """Schreibt Status und Protokoll des Laufs (nur root schreibt in den Statusordner)."""

    def __init__(self, settings: UpdateSettings) -> None:
        self.dir = settings.state_dir
        self.status: dict[str, Any] = {}

    def update(self, **fields: Any) -> None:
        self.status |= fields | {"updated_at": clock.utcnow().isoformat()}
        tmp = self.dir / f".{state.STATUS_FILE}.{uuid.uuid4().hex}"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o644)
        with os.fdopen(fd, "w", encoding="utf-8") as out:
            json.dump(self.status, out)
        tmp.replace(self.dir / state.STATUS_FILE)

    def log(self, line: str) -> None:
        logger.info(line)
        with (self.dir / state.LOG_FILE).open("a", encoding="utf-8") as out:
            out.write(f"{clock.utcnow():%H:%M:%S} {line}\n")


def read_request(settings: UpdateSettings) -> dict[str, str] | None:
    """Liest und entfernt den Auftrag.

    Der Auftragsordner liegt in einem Verzeichnis des Dienstbenutzers. Deshalb wird er selbst
    ohne Verknüpfungen geöffnet (O_NOFOLLOW) und Lesen wie Löschen geschehen relativ zu ihm –
    ein ausgetauschter Ordner oder eine Verknüpfung lenkt root nicht auf fremde Dateien.
    """
    try:
        dir_fd = os.open(settings.request_dir, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except FileNotFoundError:
        return None
    except OSError:
        raise UpdateError("Der Auftragsordner ist kein normaler Ordner.") from None
    try:
        try:
            fd = os.open(
                state.REQUEST_FILE,
                os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
                dir_fd=dir_fd,
            )
        except FileNotFoundError:
            return None
        except OSError:
            _unlink(dir_fd)
            raise UpdateError("Der Update-Auftrag ist keine normale Datei.") from None
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_REQUEST_BYTES:
                raise UpdateError("Der Update-Auftrag ist ungültig.")
            raw = os.read(fd, MAX_REQUEST_BYTES)
        finally:
            os.close(fd)
            _unlink(dir_fd)
    finally:
        os.close(dir_fd)
    try:
        data = json.loads(raw)
    except ValueError:
        raise UpdateError("Der Update-Auftrag ist ungültig.") from None
    if not isinstance(data, dict):
        raise UpdateError("Der Update-Auftrag ist ungültig.")
    version = str(data.get("version") or "")
    parsed = parse_version(version)
    if parsed is None or version.startswith("v"):
        raise UpdateError("Der Update-Auftrag enthält keine gültige Versionsnummer.")
    user = "".join(ch for ch in str(data.get("requested_by") or "") if ch.isprintable())[:64]
    return {"version": ".".join(map(str, parsed)), "requested_by": user}


def _unlink(dir_fd: int) -> None:
    with contextlib.suppress(FileNotFoundError):
        os.unlink(state.REQUEST_FILE, dir_fd=dir_fd)


def read_token(settings: UpdateSettings) -> str | None:
    """Fragt den Token beim Dienstbenutzer ab (der hat Zugriff auf Datenbank und Schlüssel)."""
    if not settings.token_command:
        return None
    try:
        result = subprocess.run(  # noqa: S603 – Befehl aus der root-eigenen Konfiguration
            settings.token_command,
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        raise UpdateError("Der Token konnte nicht gelesen werden.") from None
    if result.returncode != 0:
        raise UpdateError("Der Token konnte nicht gelesen werden.")
    token = result.stdout.strip()
    if not token:
        return None
    # Der Wert stammt vom Dienstbenutzer: nur ein Token im erwarteten Format wird verwendet
    if not TOKEN_RE.fullmatch(token):
        raise UpdateError("Der hinterlegte Token hat ein ungültiges Format.")
    return token


def _expected_checksum(path: Path, filename: str) -> str:
    text = path.read_text("utf-8", errors="replace").strip()
    parts = text.split()
    if len(parts) != 2 or parts[1].lstrip("*") != filename or len(parts[0]) != 64:
        raise UpdateError("Die Prüfsummendatei des Releases ist ungültig.")
    try:
        int(parts[0], 16)
    except ValueError:
        raise UpdateError("Die Prüfsummendatei des Releases ist ungültig.") from None
    return parts[0].lower()


def extract_release(archive: Path, target: Path, version: str) -> Path:
    """Entpackt das Paket sicher und prüft die Prüfsummen aller Dateien."""
    top = f"nexora-{version}"
    with tarfile.open(archive, "r:gz") as tar:
        members = []
        total = 0
        for member in tar:
            members.append(member)
            total += max(member.size, 0)
            if len(members) > MAX_MEMBERS or total > MAX_UNPACKED_BYTES:
                raise UpdateError("Das Update-Paket ist entpackt zu groß.")
        for member in members:
            name = PurePosixPath(member.name)
            if name.is_absolute() or ".." in name.parts or name.parts[0] != top:
                raise UpdateError("Das Update-Paket enthält unerwartete Pfade.")
            if not (member.isfile() or member.isdir()):
                raise UpdateError("Das Update-Paket enthält unerwartete Einträge.")
        # „data“-Filter: keine Gerätedateien, keine Rechte-Tricks, nichts außerhalb
        tar.extractall(target, filter="data")
    root = target / top
    if (root / "VERSION").read_text("utf-8").strip() != version:
        raise UpdateError("Die Version im Paket passt nicht zum Release.")
    sums = root / "SHA256SUMS"
    if not sums.is_file():
        raise UpdateError("Dem Paket fehlt die Prüfsummenliste.")
    listed: set[str] = set()
    for line in sums.read_text("utf-8").splitlines():
        if not line.strip():
            continue
        digest, _, rel = line.partition("  ")
        rel_path = PurePosixPath(rel)
        if rel_path.is_absolute() or ".." in rel_path.parts or not rel:
            raise UpdateError("Die Prüfsummenliste des Pakets ist ungültig.")
        file = root / rel
        if not file.is_file() or hashlib.sha256(file.read_bytes()).hexdigest() != digest:
            raise UpdateError(f"Prüfsumme stimmt nicht: {rel}")
        listed.add(rel)
    for required in ("update.sh", "install.sh", "VERSION"):
        if required not in listed:
            raise UpdateError(f"Dem Paket fehlt {required}.")
    present = {p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file()} - {
        "SHA256SUMS"
    }
    if present - listed:
        raise UpdateError("Das Paket enthält Dateien ohne Prüfsumme.")
    return root


Runner = Callable[[Path, Path, int], int]


def run_update_script(release: Path, log_file: Path, timeout: int) -> int:
    with log_file.open("a", encoding="utf-8") as out:
        try:
            return subprocess.run(  # noqa: S603 – geprüftes Skript aus dem Release
                [str(release / "update.sh")],
                cwd=release,
                stdout=out,
                stderr=subprocess.STDOUT,
                stdin=subprocess.DEVNULL,
                timeout=timeout,
                check=False,
                env={
                    "PATH": "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin",
                    "LANG": "C.UTF-8",
                },
            ).returncode
        except subprocess.TimeoutExpired:
            out.write("Zeitüberschreitung beim Update.\n")
            return 124


async def apply(
    settings: UpdateSettings,
    *,
    current_version: str = __version__,
    runner: Runner = run_update_script,
    token_reader: Callable[[UpdateSettings], str | None] = read_token,
) -> int:
    """Führt einen anstehenden Auftrag aus. 0 = kein Auftrag oder erfolgreich."""
    settings.state_dir.mkdir(mode=0o755, parents=True, exist_ok=True)
    run = _Run(settings)
    try:
        request = read_request(settings)
    except UpdateError as exc:
        run.update(state="failed", message=str(exc), finished_at=clock.utcnow().isoformat())
        return 1
    if request is None:
        return 0
    version = request["version"]
    (settings.state_dir / state.LOG_FILE).write_text("", "utf-8")
    run.status = {}
    run.update(
        state="running",
        version=version,
        from_version=current_version,
        requested_by=request["requested_by"],
        started_at=clock.utcnow().isoformat(),
        finished_at=None,
        step="Release prüfen",
        message=None,
    )
    work = settings.state_dir / "work"
    try:
        run.log(f"Update {current_version} → {version} angefordert von {request['requested_by']}")
        if not is_newer(version, current_version):
            raise UpdateError(f"Version {version} ist nicht neuer als {current_version}.")
        client = GitHubClient(
            settings.repository, token_reader(settings), timeout=settings.timeout_seconds
        )
        release = await client.by_version(version)
        if release.version != version or release.tarball is None or release.checksum is None:
            raise UpdateError("Das Release enthält kein Installationspaket.")
        shutil.rmtree(work, ignore_errors=True)
        work.mkdir(mode=0o700)
        run.update(step="Herunterladen")
        run.log(f"Lade {release.tarball.name} aus {settings.repository}")
        sums_file = work / release.checksum.name
        await client.download(release.checksum, sums_file, 4096)
        expected = _expected_checksum(sums_file, release.tarball.name)
        archive = work / release.tarball.name
        actual = await client.download(release.tarball, archive, settings.max_download_bytes)
        if actual != expected:
            raise UpdateError("Die Prüfsumme des Pakets stimmt nicht – Update abgebrochen.")
        run.log("Prüfsumme in Ordnung")
        run.update(step="Paket prüfen")
        extracted = extract_release(archive, work / "paket", version)
        run.log("Paket entpackt, alle Prüfsummen in Ordnung")
        run.update(step="Sichern und installieren")
        code = runner(
            extracted, settings.state_dir / state.LOG_FILE, settings.install_timeout_seconds
        )
        if code != 0:
            raise UpdateError(
                "Die Installation ist fehlgeschlagen; die vorherige Version wurde "
                "wiederhergestellt (Details im Protokoll)."
            )
        run.log(f"Nexora {version} ist aktiv")
        run.update(
            state="succeeded",
            step="Fertig",
            message=f"Nexora {version} ist installiert.",
            finished_at=clock.utcnow().isoformat(),
        )
        return 0
    except UpdateError as exc:
        run.log(f"Fehler: {exc}")
        run.update(state="failed", message=str(exc), finished_at=clock.utcnow().isoformat())
        return 1
    except Exception as exc:  # unerwartet: festhalten statt still abbrechen
        logger.exception("Update fehlgeschlagen")
        run.log(f"Unerwarteter Fehler: {type(exc).__name__}")
        run.update(
            state="failed",
            message=f"Unerwarteter Fehler ({type(exc).__name__}).",
            finished_at=clock.utcnow().isoformat(),
        )
        return 1
    finally:
        shutil.rmtree(work, ignore_errors=True)


def main(settings: UpdateSettings) -> int:
    if os.geteuid() != 0:
        raise UpdateError("Der Updater muss als root laufen (nexora-update.service).")
    return asyncio.run(apply(settings))
