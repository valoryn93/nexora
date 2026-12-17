"""Phase 9: PDF-Berichte."""

from __future__ import annotations

import shutil
import subprocess
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete, select, update

from nexora.api.app import create_app
from nexora.core.config import ReportSettings, Settings
from nexora.db.models import Job, JobStatus, Report, Role
from nexora.jobs.worker import Worker
from nexora.reports import pdf
from nexora.reports.data import AssetSection, ReportData
from nexora.services import reports as report_service
from tests.authhelpers import csrf, logged_in, make_user, reset_users

API = "/api/v1"
NEEDS_PDFTOTEXT = pytest.mark.skipif(shutil.which("pdftotext") is None, reason="pdftotext fehlt")


def _pdf_text(path: Path) -> str:
    return subprocess.run(
        ["pdftotext", "-layout", str(path), "-"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout


def test_text_escaping_and_slug() -> None:
    assert pdf.text("<b>&") == "&lt;b&gt;&amp;"
    assert report_service.slug("Büro-Drucker / 2.OG") == "buero-drucker-2-og"
    assert report_service.slug("!!!") == "asset"
    name = report_service.filename_for("asset", "../etc/passwd", datetime(2026, 12, 16, tzinfo=UTC))
    assert name.startswith("nexora-asset-etc-passwd-20261216-000000-") and name.endswith(".pdf")


def test_path_of_rejects_traversal(tmp_path: Path) -> None:
    settings = ReportSettings(directory=tmp_path)
    good = Report(filename="nexora-gesamt.pdf")
    assert report_service.path_of(settings, good) == (tmp_path / "nexora-gesamt.pdf").resolve()
    for bad in ("../x.pdf", ".hidden.pdf", "a/b.pdf"):
        with pytest.raises(Exception, match="nicht verfügbar"):
            report_service.path_of(settings, Report(filename=bad))


@NEEDS_PDFTOTEXT
def test_render_markdown_and_hostile_text(tmp_path: Path) -> None:
    section = AssetSection(
        id=uuid.uuid4(),
        name="nas <script>",
        type_label="NAS",
        status="aktiv",
        hostname="nas.lan",
        parent=None,
        location="Keller",
        description="Speicher & Backup",
        manufacturer_model=None,
        tags=["kern"],
        network={
            "primary_address": "192.168.10.5",
            "subnet_mask": "255.255.255.0",
            "interface": "eth0",
            "gateway": "192.168.10.1",
            "dns_servers": ["192.168.10.1"],
        },
        facts=[("Betriebssystem", "Debian 13")],
        interfaces=[("eth0", "bc:24:11:00:00:05", "192.168.10.5/24")],
        services=[("SMB", "TCP 445")],
        access=[("Web", "Ablage: Vaultwarden › NAS")],
        doc="# Aufbau\n\n**RAID 1** mit `mdadm` <font color=red>x</font>\n\n"
        "- Platte A\n- Platte B\n\n"
        "| Spalte | Wert |\n|---|---|\n| a | b |\n\n```\nzpool status\n```\n[Link](https://nas.lan)",
    )
    data = ReportData(
        title="Asset nas", assets=[section], warnings=[("critical", "Keine Sicherung")]
    )
    target = tmp_path / "x.pdf"
    pdf.render(data, target, generated_at=datetime(2026, 12, 16, 9, 30, tzinfo=UTC))
    content = _pdf_text(target)
    for expected in (
        "Asset nas",
        "nas <script>",
        "RAID 1",
        "Platte B",
        "zpool status",
        "Vaultwarden",
        "Keine Sicherung",
        "192.168.10.5/24",
        "<font color=red>x</font>",
        "Link (https://nas.lan)",
        "16.12.2026 09:30",
    ):
        assert expected in content, expected


# ------------------------------------------------------------------ API und Job


@pytest.fixture
def report_settings(migrated_settings: Settings, tmp_path: Path) -> Settings:
    return migrated_settings.model_copy(
        update={"reports": ReportSettings(directory=tmp_path / "reports", retention_days=30)}
    )


@pytest.fixture
async def app(report_settings: Settings) -> AsyncIterator[FastAPI]:
    application = create_app(report_settings)
    async with application.router.lifespan_context(application):
        await reset_users(application)
        async with application.state.session_factory() as db:
            await db.execute(delete(Report))
            await db.commit()
        yield application


async def _client(app: FastAPI, name: str, role: Role) -> AsyncClient:
    await make_user(app, name, role)
    client = AsyncClient(
        transport=ASGITransport(app=app, raise_app_exceptions=False), base_url="https://testserver"
    )
    await logged_in(client, name)
    return client


@pytest.fixture
async def admin(app: FastAPI) -> AsyncIterator[AsyncClient]:
    client = await _client(app, "chef", Role.ADMIN)
    yield client
    await client.aclose()


@pytest.fixture
async def reader(app: FastAPI) -> AsyncIterator[AsyncClient]:
    client = await _client(app, "leser", Role.READONLY)
    yield client
    await client.aclose()


async def _post(client: AsyncClient, path: str, body: Any = None) -> Any:
    return await client.post(API + path, json=body, headers=csrf(client))


async def _run_job(app: FastAPI, settings: Settings, job_id: str) -> Job:
    worker = Worker(settings, engine=app.state.engine, worker_id="report-worker")
    assert await worker.run_once() is True
    async with app.state.session_factory() as db:
        job: Job | None = await db.get(Job, uuid.UUID(job_id))
        assert job is not None
        return job


@NEEDS_PDFTOTEXT
async def test_report_flow(
    admin: AsyncClient, reader: AsyncClient, app: FastAPI, report_settings: Settings, tmp_path: Path
) -> None:
    created = await _post(admin, "/assets", {"name": "pve1", "asset_type": "pve_node"})
    asset_id = created.json()["asset"]["id"]
    await _post(admin, "/assets", {"name": "web01", "asset_type": "lxc", "parent_id": asset_id})
    await _post(
        admin,
        "/services",
        {"asset_id": asset_id, "name": "Weboberfläche", "url": "https://pve1.lan:8006"},
    )
    await _post(
        admin,
        "/access-refs",
        {"name": "Root", "username": "root", "storage_location": "Vaultwarden"},
    )
    await _post(admin, "/networks", {"name": "Server", "cidr": "192.168.10.0/24", "vlan_id": 10})

    assert (await _post(reader, "/reports", {"scope": "all"})).status_code == 403
    assert (
        await _post(admin, "/reports", {"scope": "asset", "asset_id": str(uuid.uuid4())})
    ).status_code == 404
    started = await _post(admin, "/reports", {"scope": "all"})
    assert started.status_code == 202, started.text
    assert (await _post(admin, "/reports", {"scope": "all"})).status_code == 409
    job = await _run_job(app, report_settings, started.json()["job_id"])
    assert job.status == JobStatus.SUCCEEDED, job.error

    listed = (await reader.get(f"{API}/reports")).json()
    assert len(listed) == 1 and listed[0]["scope"] == "all"
    download = await reader.get(f"{API}/reports/{listed[0]['id']}/download")
    assert download.status_code == 200
    assert download.headers["content-type"] == "application/pdf"
    assert "attachment" in download.headers["content-disposition"]
    assert download.content.startswith(b"%PDF")
    stored = report_settings.reports.directory / listed[0]["filename"]
    assert stored.stat().st_mode & 0o777 == 0o640
    text = _pdf_text(stored)
    for expected in (
        "Homelab-Dokumentation",
        "pve1",
        "web01",
        "Weboberfläche",
        "Vaultwarden",
        "192.168.10.0/24",
        "Proxmox-Host",
    ):
        assert expected in text, expected

    # Vorschau im Browser: inline und mit object-src für den PDF-Betrachter
    preview = await reader.get(
        f"{API}/reports/{listed[0]['id']}/download", params={"inline": "true"}
    )
    assert preview.status_code == 200
    assert preview.headers["content-disposition"].startswith("inline")
    assert "object-src 'self'" in preview.headers["content-security-policy"]
    assert "frame-ancestors 'none'" in preview.headers["content-security-policy"]

    # Kurzfassung: ohne Steckbriefe, eigener Dateiname
    short = await _post(admin, "/reports", {"scope": "all", "detail": "compact"})
    assert short.status_code == 202
    assert (
        await _run_job(app, report_settings, short.json()["job_id"])
    ).status.value == "succeeded"
    compact = next(
        r for r in (await reader.get(f"{API}/reports")).json() if "Kurzfassung" in r["title"]
    )
    assert compact["filename"].startswith("nexora-kurz-")
    short_text = _pdf_text(report_settings.reports.directory / compact["filename"])
    assert "Inventar" in short_text and "Asset-Steckbriefe" not in short_text
    assert "Asset-Steckbriefe" in text
    assert (await _post(admin, "/reports", {"scope": "all", "detail": "riesig"})).status_code == 422

    single = await _post(admin, "/reports", {"scope": "asset", "asset_id": asset_id})
    job = await _run_job(app, report_settings, single.json()["job_id"])
    assert job.status == JobStatus.SUCCEEDED, job.error
    newest = (await reader.get(f"{API}/reports")).json()[0]
    assert newest["filename"].startswith("nexora-asset-pve1-") and newest["title"] == "Asset pve1"

    # Aufbewahrung: alte Berichte werden beim nächsten Lauf entfernt
    async with app.state.session_factory() as db:
        await db.execute(
            update(Report)
            .where(Report.scope == "all")
            .values(created_at=datetime.now(UTC) - timedelta(days=40))
        )
        await db.commit()
    again = await _post(admin, "/reports", {"scope": "all"})
    job = await _run_job(app, report_settings, again.json()["job_id"])
    assert job.result is not None and job.result["removed"] == 2  # Gesamtbericht und Kurzfassung
    assert not stored.exists()

    # Löschen
    assert (
        await reader.delete(f"{API}/reports/{newest['id']}", headers=csrf(reader))
    ).status_code == 403
    assert (
        await admin.delete(f"{API}/reports/{newest['id']}", headers=csrf(admin))
    ).status_code == 204
    assert not (report_settings.reports.directory / newest["filename"]).exists()
    # Fehlende Datei
    async with app.state.session_factory() as db:
        remaining = (await db.execute(select(Report))).scalars().one()
    (report_settings.reports.directory / remaining.filename).unlink()
    assert (await reader.get(f"{API}/reports/{remaining.id}/download")).status_code == 404


async def test_scheduled_report_and_unwritable_directory(
    app: FastAPI, migrated_settings: Settings, tmp_path: Path
) -> None:
    blocker = tmp_path / "datei"
    blocker.write_text("x")
    settings = migrated_settings.model_copy(
        update={"reports": ReportSettings(directory=blocker / "reports")}
    )
    async with app.state.session_factory() as db:
        from nexora.jobs import queue

        job = await queue.enqueue(db, "report.scheduled", {})
        await db.commit()
    assert job is not None
    worker = Worker(settings, engine=app.state.engine, worker_id="report-worker-2")
    assert await worker.run_once() is True
    async with app.state.session_factory() as db:
        done = await db.get(Job, job.id)
        assert done is not None and done.status == JobStatus.FAILED
        assert "nicht nutzbar" in (done.error or "")


async def test_delete_report_without_permission_keeps_entry(
    admin: AsyncClient, app: FastAPI, report_settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Fehler bis 1.0.0: Die API durfte Berichte nicht löschen („Unbekannter Fehler“)."""
    directory = report_settings.reports.directory
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "nexora-gesamt-test.pdf").write_bytes(b"%PDF-1.4")
    async with app.state.session_factory() as db:
        report = Report(scope="all", title="Test", filename="nexora-gesamt-test.pdf", size_bytes=8)
        db.add(report)
        await db.commit()
        report_id = report.id

    def denied(self: Path, missing_ok: bool = False) -> None:
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(Path, "unlink", denied)
    response = await admin.delete(f"{API}/reports/{report_id}", headers=csrf(admin))
    assert response.status_code == 503
    assert "Schreibrecht" in response.json()["detail"]
    monkeypatch.undo()
    async with app.state.session_factory() as db:
        assert await db.get(Report, report_id) is not None
    response = await admin.delete(f"{API}/reports/{report_id}", headers=csrf(admin))
    assert response.status_code == 204


async def test_bulk_delete_collects_errors(
    admin: AsyncClient,
    reader: AsyncClient,
    app: FastAPI,
    report_settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    directory = report_settings.reports.directory
    directory.mkdir(parents=True, exist_ok=True)
    ids = []
    async with app.state.session_factory() as db:
        for name in ("a", "b", "c"):
            (directory / f"nexora-gesamt-{name}.pdf").write_bytes(b"%PDF-1.4")
            report = Report(
                scope="all",
                title=f"Bericht {name}",
                filename=f"nexora-gesamt-{name}.pdf",
                size_bytes=8,
            )
            db.add(report)
            await db.flush()
            ids.append(str(report.id))
        await db.commit()

    body = {"ids": ids[:2]}
    forbidden = await reader.post(f"{API}/reports/bulk-delete", json=body, headers=csrf(reader))
    assert forbidden.status_code == 403
    original = Path.unlink

    def deny_b(self: Path, missing_ok: bool = False) -> None:
        if self.name == "nexora-gesamt-b.pdf":
            raise PermissionError(13, "Permission denied")
        original(self, missing_ok=missing_ok)

    monkeypatch.setattr(Path, "unlink", deny_b)
    response = await admin.post(
        f"{API}/reports/bulk-delete",
        json={"ids": [*ids[:2], ids[0], str(uuid.uuid4())]},
        headers=csrf(admin),
    )
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["deleted"] == 1
    assert len(result["errors"]) == 1 and "Bericht b" in result["errors"][0]
    async with app.state.session_factory() as db:
        assert await db.get(Report, uuid.UUID(ids[0])) is None
        assert await db.get(Report, uuid.UUID(ids[1])) is not None
        assert await db.get(Report, uuid.UUID(ids[2])) is not None
    assert not (directory / "nexora-gesamt-a.pdf").exists()
