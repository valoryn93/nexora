"""Update-Funktion: GitHub-Client, Prüf-Job, API und Root-Updater (ohne Netzwerk)."""

from __future__ import annotations

import hashlib
import io
import json
import tarfile
from collections.abc import AsyncIterator, Callable, Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from nexora import __version__
from nexora.api.app import create_app
from nexora.core.config import Settings, UpdateSettings
from nexora.db.models import AuditEvent, Job, JobStatus, Role, Secret
from nexora.jobs.worker import Worker
from nexora.update import apply, github, state
from tests.authhelpers import csrf, logged_in, make_user, reset_users

API = "/api/v1"
REPO = "valoryn93/nexora"
TOKEN = "github_pat_" + "A1b2C3d4E5" * 3
NEW = "9.0.0"


# ------------------------------------------------------------------ Test-Paket und GitHub-Attrappe


def make_package(tmp: Path, version: str, *, tamper: str | None = None) -> bytes:
    """Baut ein Paket wie build-release.sh (mit SHA256SUMS)."""
    root = tmp / f"nexora-{version}"
    root.mkdir(parents=True)
    files = {
        "VERSION": f"{version}\n",
        "update.sh": "#!/bin/sh\necho update ok\n",
        "install.sh": "#!/bin/sh\necho install\n",
        "wheels/nexora.whl": "wheel",
    }
    for name, content in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(content)
    sums = "".join(
        f"{hashlib.sha256((root / n).read_bytes()).hexdigest()}  {n}\n" for n in sorted(files)
    )
    (root / "SHA256SUMS").write_text(sums)
    if tamper:
        (root / tamper).write_text("manipuliert")
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as tar:
        tar.add(root, arcname=root.name)
    return buffer.getvalue()


class FakeGitHub:
    """GitHub-API mit Releases; Downloads leiten wie GitHub auf einen anderen Host um."""

    def __init__(self, version: str, package: bytes, *, checksum: str | None = None) -> None:
        self.version = version
        self.package = package
        self.checksum = checksum or hashlib.sha256(package).hexdigest()
        self.status = 200
        self.redirect_host = "objects.githubusercontent.com"
        self.requests: list[httpx.Request] = []

    def release(self) -> dict[str, Any]:
        name = f"nexora-{self.version}.tar.gz"
        return {
            "tag_name": f"v{self.version}",
            "body": "## Neu\n- Update-Funktion",
            "html_url": f"https://github.com/{REPO}/releases/tag/v{self.version}",
            "published_at": "2026-12-18T08:00:00Z",
            "assets": [
                {"id": 1, "name": name, "size": len(self.package)},
                {"id": 2, "name": f"{name}.sha256", "size": 100},
            ],
        }

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path = request.url.path
        if request.url.host == "api.github.com":
            if self.status != 200:
                return httpx.Response(self.status)
            if path in (
                f"/repos/{REPO}/releases/latest",
                f"/repos/{REPO}/releases/tags/v{self.version}",
            ):
                return httpx.Response(200, json=self.release())
            if path.startswith(f"/repos/{REPO}/releases/assets/"):
                asset = path.rsplit("/", 1)[1]
                return httpx.Response(
                    302, headers={"location": f"https://{self.redirect_host}/blob/{asset}"}
                )
            return httpx.Response(404)
        if path == "/blob/1":
            return httpx.Response(200, content=self.package)
        if path == "/blob/2":
            text = f"{self.checksum}  nexora-{self.version}.tar.gz\n"
            return httpx.Response(200, content=text.encode())
        return httpx.Response(404)


@pytest.fixture
def fake_github() -> Iterator[Callable[[FakeGitHub], None]]:
    def install(fake: FakeGitHub) -> None:
        github.transport_override = httpx.MockTransport(fake)

    yield install
    github.transport_override = None


# ------------------------------------------------------------------ GitHub-Client


async def test_client_reads_latest_and_sends_token_only_to_api(
    tmp_path: Path, fake_github: Callable[[FakeGitHub], None]
) -> None:
    fake = FakeGitHub(NEW, make_package(tmp_path, NEW))
    fake_github(fake)
    client = github.GitHubClient(REPO, TOKEN)
    release = await client.latest()
    assert release.version == NEW and release.installable
    assert release.url and release.url.startswith("https://github.com/")
    target = tmp_path / "paket.tar.gz"
    assert release.tarball is not None
    digest = await client.download(release.tarball, target, 10_000_000)
    assert digest == fake.checksum
    for request in fake.requests:
        has_token = "authorization" in request.headers
        assert has_token == (request.url.host == "api.github.com"), request.url


async def test_client_errors(tmp_path: Path, fake_github: Callable[[FakeGitHub], None]) -> None:
    fake = FakeGitHub(NEW, make_package(tmp_path, NEW))
    fake_github(fake)
    client = github.GitHubClient(REPO, None)
    fake.status = 404
    with pytest.raises(github.UpdateError, match="Token"):
        await client.latest()
    fake.status = 401
    with pytest.raises(github.UpdateError, match="ungültig"):
        await client.latest()
    fake.status = 200
    release = await client.latest()
    assert release.tarball is not None
    # Weiterleitung auf einen fremden Server wird nicht verfolgt
    fake.redirect_host = "boese.example"
    with pytest.raises(github.UpdateError, match="unerwarteten Server"):
        await client.download(release.tarball, tmp_path / "x", 10_000_000)
    fake.redirect_host = "objects.githubusercontent.com"
    with pytest.raises(github.UpdateError, match="größer"):
        await client.download(release.tarball, tmp_path / "x", 10)


def test_versions() -> None:
    assert github.parse_version("v1.2.3") == (1, 2, 3)
    assert github.parse_version("1.2") is None
    assert github.parse_version("1.2.3-rc1") is None
    assert github.is_newer("1.10.0", "1.9.9")
    assert not github.is_newer("1.0.0", "1.0.0")
    assert not github.is_newer("kaputt", "1.0.0")


# ------------------------------------------------------------------ API und Prüf-Job


@pytest.fixture
def upd_settings(migrated_settings: Settings, tmp_path: Path) -> Settings:
    return migrated_settings.model_copy(
        update={
            "update": UpdateSettings(
                repository=REPO,
                request_dir=tmp_path / "auftrag",
                state_dir=tmp_path / "status",
                token_command=[],
            )
        }
    )


@pytest.fixture
async def app(upd_settings: Settings) -> AsyncIterator[FastAPI]:
    application = create_app(upd_settings)
    async with application.router.lifespan_context(application):
        await reset_users(application)
        async with application.state.session_factory() as db:
            for key in (state.LATEST_KEY, state.TOKEN_KEY):
                await state._delete(db, key)
            await db.commit()
        yield application


async def _client(app: FastAPI, name: str, role: Role) -> AsyncClient:
    await make_user(app, name, role)
    client = AsyncClient(
        transport=ASGITransport(app=app, raise_app_exceptions=False), base_url="https://testserver"
    )
    await logged_in(client, name)
    return client


async def _run_check(app: FastAPI, settings: Settings, admin: AsyncClient) -> None:
    response = await admin.post(f"{API}/system/update/check", headers=csrf(admin))
    assert response.status_code == 202, response.text
    job_id = response.json()["job_id"]
    worker = Worker(settings, engine=app.state.engine, worker_id="update-worker")
    for _ in range(20):
        async with app.state.session_factory() as db:
            job = await db.get(Job, job_id)
            assert job is not None
            if job.status == JobStatus.SUCCEEDED:
                return
        await worker.run_once()
    raise AssertionError("Prüf-Job lief nicht")


async def test_update_api_flow(
    app: FastAPI,
    upd_settings: Settings,
    tmp_path: Path,
    fake_github: Callable[[FakeGitHub], None],
) -> None:
    admin = await _client(app, "chef", Role.ADMIN)
    reader = await _client(app, "leser", Role.READONLY)
    try:
        # nur Admins
        assert (await reader.get(f"{API}/system/update")).status_code == 403
        overview = (await admin.get(f"{API}/system/update")).json()
        assert overview["current_version"] == __version__
        assert overview["repository"] == REPO and overview["token_set"] is False

        # Token: Format geprüft, verschlüsselt, nie im Audit
        bad = await admin.put(
            f"{API}/system/update/token", json={"token": "x" * 19}, headers=csrf(admin)
        )
        assert bad.status_code == 422
        response = await admin.put(
            f"{API}/system/update/token", json={"token": TOKEN}, headers=csrf(admin)
        )
        assert response.status_code == 204
        async with app.state.session_factory() as db:
            secrets = (
                await db.execute(select(Secret).where(Secret.purpose == state.TOKEN_PURPOSE))
            ).scalars()
            assert all(TOKEN.encode() not in s.ciphertext for s in secrets)
            events = (
                await db.execute(select(AuditEvent).where(AuditEvent.action == "update.token_set"))
            ).scalars()
            assert all(TOKEN not in json.dumps(e.details or {}) for e in events)
        assert (await admin.get(f"{API}/system/update")).json()["token_set"] is True
        assert TOKEN not in (await admin.get(f"{API}/system/update")).text

        # Installieren ohne Prüfung geht nicht
        install = await admin.post(
            f"{API}/system/update/install", json={"version": NEW}, headers=csrf(admin)
        )
        assert install.status_code == 409

        fake = FakeGitHub(NEW, make_package(tmp_path, NEW))
        fake_github(fake)
        await _run_check(app, upd_settings, admin)
        assert any(r.headers.get("authorization") == f"Bearer {TOKEN}" for r in fake.requests)
        overview = (await admin.get(f"{API}/system/update")).json()
        assert overview["update_available"] is True
        assert overview["latest"]["version"] == NEW and overview["latest"]["installable"]
        assert "Update-Funktion" in overview["latest"]["notes"]
        summary = (await reader.get(f"{API}/system/summary")).json()
        assert summary["update_available"] == NEW

        # Nur Admins, nur die gefundene Version
        assert (
            await reader.post(
                f"{API}/system/update/install", json={"version": NEW}, headers=csrf(reader)
            )
        ).status_code == 403
        assert (
            await admin.post(
                f"{API}/system/update/install", json={"version": "9.9.9"}, headers=csrf(admin)
            )
        ).status_code == 409
        install = await admin.post(
            f"{API}/system/update/install", json={"version": NEW}, headers=csrf(admin)
        )
        assert install.status_code == 202, install.text
        assert install.json()["pending"] is True
        request = upd_settings.update.request_dir / state.REQUEST_FILE
        assert json.loads(request.read_text())["version"] == NEW
        assert oct(request.stat().st_mode & 0o777) == "0o600"
        # zweiter Auftrag während der erste wartet
        again = await admin.post(
            f"{API}/system/update/install", json={"version": NEW}, headers=csrf(admin)
        )
        assert again.status_code == 409

        # Prüfung schlägt fehl: Fehler sichtbar, letztes Release bleibt
        fake.status = 401
        await _run_check(app, upd_settings, admin)
        overview = (await admin.get(f"{API}/system/update")).json()
        assert "Token" in overview["check_error"]
        assert overview["latest"]["version"] == NEW

        # Token löschen
        assert (
            await admin.delete(f"{API}/system/update/token", headers=csrf(admin))
        ).status_code == 204
        assert (await admin.get(f"{API}/system/update")).json()["token_set"] is False
    finally:
        await admin.aclose()
        await reader.aclose()


# ------------------------------------------------------------------ Root-Updater


@pytest.fixture
def updater(tmp_path: Path) -> UpdateSettings:
    return UpdateSettings(
        repository=REPO,
        request_dir=tmp_path / "auftrag",
        state_dir=tmp_path / "status",
        token_command=[],
    )


def _request(settings: UpdateSettings, version: str) -> None:
    state.write_request(settings, version, "chef")


class Recorder:
    def __init__(self, code: int = 0) -> None:
        self.code = code
        self.calls: list[Path] = []

    def __call__(self, release: Path, log: Path, timeout: int) -> int:
        self.calls.append(release)
        assert (release / "update.sh").is_file()
        return self.code


async def test_apply_installs_verified_release(
    updater: UpdateSettings, tmp_path: Path, fake_github: Callable[[FakeGitHub], None]
) -> None:
    fake_github(FakeGitHub(NEW, make_package(tmp_path / "bau", NEW)))
    _request(updater, NEW)
    runner = Recorder()
    code = await apply.apply(
        updater, current_version="1.0.0", runner=runner, token_reader=lambda _: TOKEN
    )
    assert code == 0
    assert len(runner.calls) == 1
    status = state.run_status(updater)
    assert status is not None and status["state"] == "succeeded"
    assert status["from_version"] == "1.0.0" and status["version"] == NEW
    assert not (updater.request_dir / state.REQUEST_FILE).exists()
    assert not (updater.state_dir / "work").exists()
    assert any("Prüfsumme in Ordnung" in line for line in state.log_tail(updater))
    # nichts mehr zu tun
    assert await apply.apply(updater, current_version="1.0.0", runner=runner) == 0
    assert len(runner.calls) == 1


@pytest.mark.parametrize(
    ("case", "message"),
    [
        ("checksum", "Prüfsumme des Pakets"),
        ("tampered", "Prüfsumme stimmt nicht"),
        ("older", "nicht neuer"),
        ("install_failed", "wiederhergestellt"),
    ],
)
async def test_apply_refuses_bad_updates(
    case: str,
    message: str,
    updater: UpdateSettings,
    tmp_path: Path,
    fake_github: Callable[[FakeGitHub], None],
) -> None:
    package = make_package(
        tmp_path / "bau", NEW, tamper="update.sh" if case == "tampered" else None
    )
    fake_github(FakeGitHub(NEW, package, checksum="0" * 64 if case == "checksum" else None))
    _request(updater, NEW)
    runner = Recorder(code=1 if case == "install_failed" else 0)
    current = "9.5.0" if case == "older" else "1.0.0"
    code = await apply.apply(
        updater, current_version=current, runner=runner, token_reader=lambda _: None
    )
    assert code == 1
    status = state.run_status(updater)
    assert status is not None and status["state"] == "failed"
    assert message in status["message"]
    assert len(runner.calls) == (1 if case == "install_failed" else 0)


def test_extract_rejects_path_traversal(tmp_path: Path) -> None:
    archive = tmp_path / "boese.tar.gz"
    with tarfile.open(archive, "w:gz") as tar:
        data = b"x"
        info = tarfile.TarInfo("nexora-9.0.0/../../etc/evil")
        info.size = len(data)
        tar.addfile(info, io.BytesIO(data))
    with pytest.raises(github.UpdateError, match="unerwartete Pfade"):
        apply.extract_release(archive, tmp_path / "ziel", NEW)
    link = tmp_path / "link.tar.gz"
    with tarfile.open(link, "w:gz") as tar:
        info = tarfile.TarInfo("nexora-9.0.0/update.sh")
        info.type = tarfile.SYMTYPE
        info.linkname = "/bin/sh"
        tar.addfile(info)
    with pytest.raises(github.UpdateError, match="unerwartete Einträge"):
        apply.extract_release(link, tmp_path / "ziel2", NEW)


async def test_apply_rejects_bad_requests(updater: UpdateSettings, tmp_path: Path) -> None:
    updater.request_dir.mkdir(parents=True)
    request = updater.request_dir / state.REQUEST_FILE
    # Verknüpfung statt Datei
    secret = tmp_path / "geheim"
    secret.write_text("streng geheim")
    request.symlink_to(secret)
    assert await apply.apply(updater, runner=Recorder()) == 1
    status = state.run_status(updater)
    assert status is not None and "normale Datei" in status["message"]
    assert not request.exists() and secret.exists()
    # Unsinn als Version
    request.write_text(json.dumps({"version": "1.0.0; rm -rf /", "requested_by": "x"}))
    assert await apply.apply(updater, runner=Recorder()) == 1
    assert "Versionsnummer" in (state.run_status(updater) or {})["message"]


def test_run_status_marks_stale_runs(updater: UpdateSettings) -> None:
    updater.state_dir.mkdir(parents=True)
    (updater.state_dir / state.STATUS_FILE).write_text(
        json.dumps({"state": "running", "updated_at": "2020-01-01T00:00:00+00:00", "x": "y"})
    )
    status = state.run_status(updater)
    assert status is not None and status["state"] == "failed" and "x" not in status


async def test_apply_ignores_swapped_request_dir(updater: UpdateSettings, tmp_path: Path) -> None:
    """Der Dienstbenutzer ersetzt den Auftragsordner durch eine Verknüpfung auf einen
    fremden Ordner: root darf dort nichts lesen oder löschen."""
    foreign = tmp_path / "fremd"
    foreign.mkdir()
    victim = foreign / state.REQUEST_FILE
    victim.write_text(json.dumps({"version": NEW, "requested_by": "x"}))
    updater.request_dir.symlink_to(foreign, target_is_directory=True)
    runner = Recorder()
    assert await apply.apply(updater, runner=runner) == 1
    assert victim.exists(), "root hat eine fremde Datei gelöscht"
    assert runner.calls == []
    assert "kein normaler Ordner" in (state.run_status(updater) or {})["message"]


def test_token_from_service_user_is_validated(updater: UpdateSettings) -> None:
    ok = updater.model_copy(update={"token_command": ["echo", TOKEN]})
    assert apply.read_token(ok) == TOKEN
    empty = updater.model_copy(update={"token_command": ["true"]})
    assert apply.read_token(empty) is None
    bad = updater.model_copy(
        update={"token_command": ["printf", "abc\\r\\nX-Evil: 1aaaaaaaaaaaaa"]}
    )
    with pytest.raises(github.UpdateError, match="ungültiges Format"):
        apply.read_token(bad)
    failing = updater.model_copy(update={"token_command": ["false"]})
    with pytest.raises(github.UpdateError, match="nicht gelesen"):
        apply.read_token(failing)


def test_extract_rejects_huge_unpacked_size(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(apply, "MAX_UNPACKED_BYTES", 1024)
    archive = tmp_path / "gross.tar.gz"
    with tarfile.open(archive, "w:gz") as tar:
        data = b"0" * 4096  # komprimiert winzig, entpackt über der Grenze
        info = tarfile.TarInfo("nexora-9.0.0/gross.bin")
        info.size = len(data)
        tar.addfile(info, io.BytesIO(data))
    with pytest.raises(github.UpdateError, match="entpackt zu groß"):
        apply.extract_release(archive, tmp_path / "ziel", NEW)
    assert not (tmp_path / "ziel").exists()
