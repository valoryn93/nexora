"""1.2.0: Standorte, erweiterte Netze und Zugänge, Vorlagen, Einträge, Notfallexport."""

from __future__ import annotations

import datetime as dt
import io
import json
import uuid
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import py7zr
import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select, update

from nexora.api.app import create_app
from nexora.core.config import Settings
from nexora.core.errors import ValidationFailed
from nexora.db.models import AuditEvent, Role, Secret, User
from nexora.emergency import sevenzip
from nexora.knowledge import fields as fdef
from nexora.reports import data as report_data
from nexora.reports import pdf
from nexora.services import knowledge
from nexora.services.networks import normalize_range, parse_cidr
from tests.authhelpers import PASSWORD, csrf, logged_in, make_user, reset_users

API = "/api/v1"
PASSPHRASE = "Notfall-Kiste-im-Keller-2026"

# ------------------------------------------------------------------ Einheiten


def _unpack(archive: bytes, password: str, target: Path) -> dict[str, bytes]:
    with py7zr.SevenZipFile(io.BytesIO(archive), password=password) as z:
        z.extractall(path=target)
    return {
        str(p.relative_to(target)): p.read_bytes() for p in sorted(target.rglob("*")) if p.is_file()
    }


def test_sevenzip_number_encoding() -> None:
    assert sevenzip.number(0) == b"\x00"
    assert sevenzip.number(0x7F) == b"\x7f"
    assert sevenzip.number(0x80) == b"\x80\x80"
    assert sevenzip.number(0x3FFF) == b"\xbf\xff"
    assert sevenzip.number(0x4000) == b"\xc0\x00\x40"
    with pytest.raises(ValueError):
        sevenzip.number(-1)


def test_sevenzip_roundtrip_and_wrong_password(tmp_path: Path) -> None:
    files = [("a.txt", b"hallo " * 500), ("Ordner/ü.bin", bytes(range(256)) * 9), ("x", b"1")]
    archive = sevenzip.build(files, PASSPHRASE)
    with py7zr.SevenZipFile(io.BytesIO(archive), password=PASSPHRASE) as z:
        assert z.getnames() == ["a.txt", "Ordner/ü.bin", "x"]
    assert _unpack(archive, PASSPHRASE, tmp_path / "ok") == dict(files)
    # Dateinamen und Inhalt sind ohne Passphrase nicht lesbar
    assert "a.txt".encode("utf-16-le") not in archive
    assert "Ordner/ü.bin".encode("utf-16-le") not in archive
    assert b"hallo" not in archive
    with pytest.raises(py7zr.exceptions.PasswordRequired):
        py7zr.SevenZipFile(io.BytesIO(archive))
    with pytest.raises(Exception):  # noqa: B017 - py7zr meldet je nach Stelle verschieden
        _unpack(archive, "falsche-passphrase-123", tmp_path / "falsch")
    with pytest.raises(ValueError):
        sevenzip.build(files, "kurz")
    with pytest.raises(ValueError):
        sevenzip.build([], PASSPHRASE)


def test_field_definitions() -> None:
    fields = fdef.parse_fields(
        [
            {"key": "ssid", "label": "SSID", "type": "text", "required": True},
            {"key": "art", "label": "Art", "type": "select", "options": ["A", "B", "A"]},
            {"key": "geraete", "label": "Geräte", "type": "asset", "multiple": True},
            {"key": "ablauf", "label": "Ablauf", "type": "date", "expiry": True},
            {"key": "pw", "label": "PW", "type": "secret"},
        ]
    )
    assert fields[1].options == ("A", "B")
    bad: list[Any] = [
        [],
        [{"key": "Gross", "label": "x", "type": "text"}],
        [{"key": "a", "label": "x", "type": "text"}, {"key": "a", "label": "y", "type": "text"}],
        [{"key": "a", "label": "x", "type": "nope"}],
        [{"key": "a", "label": "x", "type": "select"}],
        [{"key": "a", "label": "x", "type": "text", "multiple": True}],
        [{"key": "a", "label": "x", "type": "text", "expiry": True}],
        [{"key": "a", "label": "x", "type": "secret", "required": True}],
        [{"key": "a", "label": "x", "type": "text", "evil": 1}],
        [{"key": "a", "label": "", "type": "text"}],
        [{"key": "a", "label": "x", "type": "text", "options": ["a"]}],
        [{"key": f"f{i}", "label": "x", "type": "text"} for i in range(41)],
    ]
    for raw in bad:
        with pytest.raises(ValidationFailed):
            fdef.parse_fields(raw)


def test_field_values() -> None:
    text = fdef.Field("t", "Text", "text", required=True)
    with pytest.raises(ValidationFailed, match="Pflichtfeld"):
        fdef.check_value(text, "  ")
    with pytest.raises(ValidationFailed, match="Klartext"):
        fdef.check_value(text, "root Passwort: geheim")
    assert fdef.check_value(text, " ok ") == "ok"
    md = fdef.Field("m", "Text", "markdown")
    # „Passwort:“ am Zeilenende (Überschrift) ist erlaubt
    assert fdef.check_value(md, "**MariaDB**\nRoot Passwort:\nsiehe Feld") is not None
    number = fdef.Field("n", "Zahl", "number")
    for raw in (True, "5", float("inf"), 1e16):
        with pytest.raises(ValidationFailed):
            fdef.check_value(number, raw)
    assert fdef.check_value(number, 1000.5) == 1000.5
    date = fdef.Field("d", "Datum", "date")
    assert fdef.check_value(date, "2027-01-31") == "2027-01-31"
    with pytest.raises(ValidationFailed):
        fdef.check_value(date, "31.01.2027")
    sel = fdef.Field("s", "Auswahl", "select", options=("A",))
    with pytest.raises(ValidationFailed):
        fdef.check_value(sel, "B")
    url = fdef.Field("u", "URL", "url")
    for raw in ("javascript:alert(1)", "https://user:pw@host/"):
        with pytest.raises(ValidationFailed):
            fdef.check_value(url, raw)
    ref = fdef.Field("r", "Ref", "asset", multiple=True)
    one = str(uuid.uuid4())
    assert fdef.check_value(ref, [one, one]) == [one]
    with pytest.raises(ValidationFailed):
        fdef.check_value(ref, ["kein-uuid"])
    with pytest.raises(ValidationFailed):
        fdef.check_value(fdef.Field("b", "B", "bool"), "ja")


def test_network_extras() -> None:
    net = parse_cidr("192.168.20.0/24")
    assert normalize_range("192.168.20.10-199", net) == "192.168.20.10-192.168.20.199"
    assert normalize_range("192.168.20.10 – 192.168.20.20", net) == "192.168.20.10-192.168.20.20"
    for raw in ("192.168.20.10", "192.168.21.1-192.168.21.5", "192.168.20.50-10", "a-b"):
        with pytest.raises(ValidationFailed):
            normalize_range(raw, net)


def test_wifi_payload() -> None:
    assert knowledge.wifi_payload("Haus;1", "p:w\\", "WPA2", False) == (
        "WIFI:T:WPA;S:Haus\\;1;P:p\\:w\\\\;;"
    )
    assert knowledge.wifi_payload("Gast", None, "WPA3", True) == "WIFI:T:nopass;S:Gast;H:true;;"
    assert knowledge.wifi_payload("Neu", "x", "WPA3", False).startswith("WIFI:T:SAE;")


def test_slugify() -> None:
    assert knowledge.slugify("Drucker & Scanner") == "drucker_scanner"
    assert knowledge.slugify("Übersicht Größe") == "uebersicht_groesse"
    assert knowledge.slugify("123") == "vorlage_123"


# ------------------------------------------------------------------ API


@pytest.fixture
async def app(migrated_settings: Settings) -> AsyncIterator[FastAPI]:
    application = create_app(migrated_settings)
    async with application.router.lifespan_context(application):
        await reset_users(application)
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


async def _grant(app: FastAPI, name: str) -> None:
    async with app.state.session_factory() as db:
        await db.execute(update(User).where(User.username == name).values(can_reveal_secrets=True))
        await db.commit()


async def _post(client: AsyncClient, path: str, body: Any = None) -> Any:
    return await client.post(API + path, json=body, headers=csrf(client))


async def _patch(client: AsyncClient, path: str, body: Any, version: int) -> Any:
    return await client.patch(
        API + path, json=body, headers=csrf(client) | {"If-Match": f'"{version}"'}
    )


async def _ok(response: Any, code: int = 200) -> Any:
    assert response.status_code == code, response.text
    return response.json() if response.content else None


async def _template(client: AsyncClient, key: str) -> dict[str, Any]:
    templates = await _ok(await client.get(API + "/doc-templates"))
    return next(t for t in templates if t["key"] == key)


async def test_builtin_templates_exist(admin: AsyncClient) -> None:
    templates = await _ok(await admin.get(API + "/doc-templates"))
    keys = [t["key"] for t in templates]
    for key in ("hinweis", "internet", "wlan", "email", "lizenz", "usv", "sicherung", "software"):
        assert key in keys
    konto = await _template(admin, "konto")
    typ = next(f for f in konto["fields"] if f["key"] == "typ")
    assert "Microsoft-Konto" in typ["options"] and "Google-Konto" in typ["options"]
    assert all(t["builtin"] for t in templates)


async def test_sites_networks_assets(admin: AsyncClient, reader: AsyncClient) -> None:
    site = await _ok(await _post(admin, "/sites", {"name": "Tatern", "address": "Hof 1"}), 201)
    assert (await _post(admin, "/sites", {"name": "Tatern"})).status_code == 409
    assert (await _post(reader, "/sites", {"name": "X"})).status_code == 403
    net = await _ok(
        await _post(
            admin,
            "/networks",
            {
                "name": "Clients",
                "cidr": "192.168.20.0/24",
                "gateway": "192.168.20.254",
                "dns_servers": ["192.168.10.1", "192.168.10.2"],
                "site_id": site["id"],
                "kind": "clients",
                "dns_suffix": "radau.lan.",
                "dhcp_range": "192.168.20.10-199",
                "ipv6_prefix": "fd00:20::/64",
            },
        ),
        201,
    )
    assert net["dns_suffix"] == "radau.lan"
    assert net["dhcp_range"] == "192.168.20.10-192.168.20.199"
    assert net["ipv6_prefix"] == "fd00:20::/64" and net["kind"] == "clients"
    for bad in (
        {"dhcp_range": "10.0.0.1-10.0.0.5"},
        {"ipv6_prefix": "10.0.0.0/8"},
        {"dns_suffix": "nicht gültig"},
        {"kind": "wlan"},
        {"site_id": str(uuid.uuid4())},
    ):
        response = await _patch(admin, f"/networks/{net['id']}", bad, net["version"])
        assert response.status_code in (404, 422), (bad, response.text)
    # Netz verkleinern: DHCP-Bereich wird gegen das neue Netz geprüft
    shrink = await _patch(admin, f"/networks/{net['id']}", {"cidr": "192.168.20.0/28"}, 1)
    assert shrink.status_code == 422

    asset = await _ok(
        await _post(
            admin,
            "/assets",
            {
                "name": "dns02",
                "asset_type": "lxc",
                "role": "PiHole Gastnetz",
                "site_id": site["id"],
                "location": "Keller",
            },
        ),
        201,
    )
    assert asset["asset"]["role"] == "PiHole Gastnetz"
    ups = await _ok(await _post(admin, "/assets", {"name": "APC", "asset_type": "ups"}), 201)
    # Auf einer USV läuft nichts
    response = await _patch(
        admin,
        f"/assets/{asset['asset']['id']}",
        {"parent_id": ups["asset"]["id"]},
        asset["asset"]["version"],
    )
    assert response.status_code == 422
    listed = await _ok(await admin.get(API + "/assets", params={"site_id": site["id"]}))
    assert [a["name"] for a in listed["items"]] == ["dns02"]
    assert listed["items"][0]["site_name"] == "Tatern"
    found = await _ok(await admin.get(API + "/assets", params={"q": "gastnetz"}))
    assert [a["name"] for a in found["items"]] == ["dns02"]
    sites = await _ok(await reader.get(API + "/sites"))
    assert sites[0]["asset_count"] == 1 and sites[0]["network_count"] == 1
    # Standort löschen: Zuordnungen werden geleert, nichts anderes geht verloren
    response = await admin.delete(f"{API}/sites/{site['id']}", headers=csrf(admin))
    assert response.status_code == 204
    detail = await _ok(await admin.get(f"{API}/assets/{asset['asset']['id']}"))
    assert detail["asset"]["site_id"] is None


async def test_access_category_and_extra_secrets(
    app: FastAPI, admin: AsyncClient, reader: AsyncClient
) -> None:
    host = await _ok(await _post(admin, "/assets", {"name": "vw01", "asset_type": "lxc"}), 201)
    other = await _ok(await _post(admin, "/assets", {"name": "vw02", "asset_type": "lxc"}), 201)
    ref = await _ok(
        await _post(
            admin,
            "/access-refs",
            {
                "name": "Vaultwarden Admin",
                "category": "admin",
                "asset_id": host["asset"]["id"],
                "password": "Haupt-Passwort-1",
            },
        ),
        201,
    )
    assert ref["category"] == "admin"
    added = await _ok(
        await _post(
            admin,
            f"/access-refs/{ref['id']}/secrets",
            {"label": "Wiederherstellungsschlüssel", "value": "abcd-efgh-ijkl"},
        ),
        201,
    )
    extra = added["extra_secrets"][0]
    assert extra["label"] == "Wiederherstellungsschlüssel" and "value" not in extra
    duplicate = await _post(
        admin,
        f"/access-refs/{ref['id']}/secrets",
        {"label": "wiederherstellungsschlüssel", "value": "x"},
    )
    assert duplicate.status_code == 409
    assert (
        await _post(reader, f"/access-refs/{ref['id']}/secrets", {"label": "PIN", "value": "1"})
    ).status_code == 403
    listed = await _ok(await reader.get(API + "/access-refs"))
    assert "abcd" not in json.dumps(listed)
    reveal = f"/access-refs/{ref['id']}/secrets/{extra['id']}/reveal"
    assert (await _post(reader, reveal)).status_code == 403
    await _grant(app, "leser")
    shown = await _post(reader, reveal)
    assert shown.json() == {"value": "abcd-efgh-ijkl"}
    assert shown.headers["cache-control"] == "no-store"
    # Kopie nimmt Kategorie und weitere Geheimnisse mit (neu verschlüsselt)
    await _ok(
        await _post(admin, f"/access-refs/{ref['id']}/copy", {"asset_ids": [other["asset"]["id"]]})
    )
    copies = await _ok(
        await admin.get(API + "/access-refs", params={"asset_id": other["asset"]["id"]})
    )
    assert copies[0]["category"] == "admin" and len(copies[0]["extra_secrets"]) == 1
    # Löschen entfernt auch die verschlüsselten Werte
    async with app.state.session_factory() as db:
        before = await db.scalar(select(func.count(Secret.id)))
    removed = await admin.delete(
        f"{API}/access-refs/{ref['id']}/secrets/{extra['id']}", headers=csrf(admin)
    )
    assert removed.status_code == 200 and removed.json()["extra_secrets"] == []
    assert (await admin.delete(f"{API}/access-refs/{ref['id']}", headers=csrf(admin))).status_code
    async with app.state.session_factory() as db:
        after = await db.scalar(select(func.count(Secret.id)))
        actions = set((await db.execute(select(AuditEvent.action))).scalars())
        details = json.dumps([e.details for e in (await db.execute(select(AuditEvent))).scalars()])
    assert before is not None and after == before - 2
    assert {"access_ref.secret_added", "access_ref.secret_revealed"} <= actions
    assert "abcd-efgh" not in details


async def test_template_crud_and_field_changes(admin: AsyncClient, reader: AsyncClient) -> None:
    body: dict[str, Any] = {
        "name": "Drucker & Scanner",
        "icon": "printer",
        "fields": [
            {"key": "modell", "label": "Modell", "type": "text", "required": True},
            {"key": "pin", "label": "Admin-PIN", "type": "secret"},
            {"key": "seit", "label": "Seit", "type": "date"},
        ],
    }
    assert (await _post(reader, "/doc-templates", body)).status_code == 403
    template = await _ok(await _post(admin, "/doc-templates", body), 201)
    assert template["key"] == "drucker_scanner" and not template["builtin"]
    assert (await _post(admin, "/doc-templates", body)).status_code == 409
    record = await _ok(
        await _post(
            admin,
            "/doc-records",
            {
                "template_id": template["id"],
                "title": "UTAX",
                "values": {"modell": "P-C3566i", "seit": "2024-01-01"},
                "secrets": {"pin": "4711"},
            },
        ),
        201,
    )
    assert record["secrets_set"] == ["pin"]
    # Typ eines belegten Felds lässt sich nicht ändern
    fields: list[dict[str, Any]] = body["fields"]
    changed = [dict(f) for f in fields]
    changed[2] = {"key": "seit", "label": "Seit", "type": "text"}
    response = await _patch(
        admin, f"/doc-templates/{template['id']}", {"fields": changed}, template["version"]
    )
    assert response.status_code == 422
    # Felder entfernen räumt Werte und Geheimnisse auf
    response = await _patch(
        admin,
        f"/doc-templates/{template['id']}",
        {"fields": [fields[0]], "name": "Drucker"},
        template["version"],
    )
    updated = await _ok(response)
    assert updated["name"] == "Drucker" and updated["record_count"] == 1
    again = await _ok(await admin.get(f"{API}/doc-records/{record['id']}"))
    assert again["values"] == {"modell": "P-C3566i"} and again["secrets_set"] == []
    blocked = await admin.delete(f"{API}/doc-templates/{template['id']}", headers=csrf(admin))
    assert blocked.status_code == 409
    await admin.delete(f"{API}/doc-records/{record['id']}", headers=csrf(admin))
    gone = await admin.delete(f"{API}/doc-templates/{template['id']}", headers=csrf(admin))
    assert gone.status_code == 204


async def test_records_secrets_links_and_warnings(
    app: FastAPI, admin: AsyncClient, reader: AsyncClient
) -> None:
    fritz = await _ok(
        await _post(admin, "/assets", {"name": "fritz.box", "asset_type": "router"}), 201
    )
    site = await _ok(await _post(admin, "/sites", {"name": "Harlingen"}), 201)
    internet = await _template(admin, "internet")
    soon = (dt.date.today() + dt.timedelta(days=10)).isoformat()
    record = await _ok(
        await _post(
            admin,
            "/doc-records",
            {
                "template_id": internet["id"],
                "title": "Glasfaser Lünecom",
                "site_id": site["id"],
                "values": {
                    "provider": "Lünecom",
                    "anschlussart": "Glasfaser",
                    "download": 1000,
                    "router": fritz["asset"]["id"],
                    "vertrag_bis": soon,
                },
                "secrets": {"portal_kennwort": "Portal-Geheim-99"},
                "pinned": True,
            },
        ),
        201,
    )
    assert record["links"][fritz["asset"]["id"]] == {"kind": "asset", "name": "fritz.box"}
    assert record["site"]["name"] == "Harlingen" and record["pinned"]
    assert "Portal-Geheim" not in json.dumps(record)
    for bad in (
        {"values": {"provider": "x", "unbekannt": 1}},
        {"values": {"provider": "x", "router": str(uuid.uuid4())}},
        {"values": {"anschlussart": "Glasfaser"}},  # Pflichtfeld fehlt
        {"values": {"provider": "x", "portal_kennwort": "klartext"}},
        {"secrets": {"provider": "x"}},
    ):
        response = await _patch(admin, f"/doc-records/{record['id']}", bad, record["version"])
        assert response.status_code == 422, (bad, response.text)
    assert (
        await _patch(reader, f"/doc-records/{record['id']}", {"title": "x"}, 1)
    ).status_code == 403
    stale = await _patch(admin, f"/doc-records/{record['id']}", {"title": "x"}, 99)
    assert stale.status_code == 412

    reveal = f"/doc-records/{record['id']}/secrets/portal_kennwort/reveal"
    assert (await _post(reader, reveal)).status_code == 403
    await _grant(app, "leser")
    assert (await _post(reader, reveal)).json() == {"value": "Portal-Geheim-99"}
    assert (
        await _post(reader, f"/doc-records/{record['id']}/secrets/tarif/reveal")
    ).status_code == 404

    pinned = await _ok(await reader.get(API + "/doc-records", params={"pinned": "true"}))
    assert [r["title"] for r in pinned] == ["Glasfaser Lünecom"]
    by_asset = await _ok(
        await reader.get(API + "/doc-records", params={"asset_id": fritz["asset"]["id"]})
    )
    assert len(by_asset) == 1
    # Suche findet Werte, aber keine Feldschlüssel und keine Geheimnisse
    assert len(await _ok(await reader.get(API + "/doc-records", params={"q": "lünecom"}))) == 1
    assert await _ok(await reader.get(API + "/doc-records", params={"q": "anschlussart"})) == []
    assert await _ok(await reader.get(API + "/doc-records", params={"q": "Portal-Geheim"})) == []
    hits = await _ok(await reader.get(API + "/search", params={"q": "glasfaser"}))
    assert hits["records"][0]["template"] == "Internetzugang"

    warns = await _ok(await reader.get(API + "/warnings"))
    expiry = [w for w in warns if w["code"] == "expiry_soon"]
    assert expiry and expiry[0]["record_id"] == record["id"]
    assert "Vertrag läuft bis" in expiry[0]["message"]

    # Geheimnis ersetzen und entfernen
    updated = await _ok(
        await _patch(
            admin,
            f"/doc-records/{record['id']}",
            {"secrets": {"portal_kennwort": None}, "pinned": False},
            record["version"],
        )
    )
    assert updated["secrets_set"] == [] and not updated["pinned"]
    async with app.state.session_factory() as db:
        events = list((await db.execute(select(AuditEvent))).scalars())
    assert "doc_record.secret_revealed" in [e.action for e in events]
    assert "Portal-Geheim" not in json.dumps([e.details for e in events])


async def test_wifi_qr(app: FastAPI, admin: AsyncClient) -> None:
    wlan = await _template(admin, "wlan")
    record = await _ok(
        await _post(
            admin,
            "/doc-records",
            {
                "template_id": wlan["id"],
                "title": "Client-WLAN",
                "values": {"ssid": "Haus", "sicherheit": "WPA2"},
                "secrets": {"kennwort": "WLAN-Kennwort-1"},
            },
        ),
        201,
    )
    path = f"/doc-records/{record['id']}/wifi-qr"
    assert (await _post(admin, path)).status_code == 403  # Recht fehlt auch Admins
    await _grant(app, "chef")
    response = await _post(admin, path)
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("image/svg+xml")
    assert response.text.startswith("<svg") and "WLAN-Kennwort" not in response.text
    internet = await _template(admin, "internet")
    other = await _ok(
        await _post(
            admin,
            "/doc-records",
            {"template_id": internet["id"], "title": "X", "values": {"provider": "X"}},
        ),
        201,
    )
    assert (await _post(admin, f"/doc-records/{other['id']}/wifi-qr")).status_code == 422


async def _fill(admin: AsyncClient) -> dict[str, Any]:
    host = await _ok(
        await _post(admin, "/assets", {"name": "host01", "asset_type": "pve_node", "role": "PVE"}),
        201,
    )
    await _ok(
        await _post(
            admin,
            "/access-refs",
            {"name": "root host01", "asset_id": host["asset"]["id"], "password": "Root-Geheim-77"},
        ),
        201,
    )
    lizenz = await _template(admin, "lizenz")
    await _ok(
        await _post(
            admin,
            "/doc-records",
            {
                "template_id": lizenz["id"],
                "title": "Windows 11 Pro",
                "values": {"produkt": "Windows 11 Pro", "geraete": [host["asset"]["id"]]},
                "secrets": {"schluessel": "AAAAA-BBBBB-CCCCC"},
            },
        ),
        201,
    )
    hinweis = await _template(admin, "hinweis")
    await _ok(
        await _post(
            admin,
            "/doc-records",
            {
                "template_id": hinweis["id"],
                "title": "Erst lesen",
                "values": {"inhalt": "Bei Stromausfall **zuerst** die USV prüfen."},
                "pinned": True,
            },
        ),
        201,
    )
    result: dict[str, Any] = host
    return result


async def test_report_never_contains_secrets(
    app: FastAPI, admin: AsyncClient, tmp_path: Any
) -> None:
    await _fill(admin)
    async with app.state.session_factory() as db:
        content = await report_data.collect(db)
    dumped = repr(content)
    assert "Root-Geheim" not in dumped and "AAAAA-BBBBB" not in dumped
    assert any(r.title == "Windows 11 Pro" for r in content.records)
    lic = next(r for r in content.records if r.title == "Windows 11 Pro")
    assert ("Lizenzschlüssel", report_data.HIDDEN_NOTE) in lic.rows
    assert ("Installiert auf", "host01") in lic.rows
    target = tmp_path / "bericht.pdf"
    pdf.render(content, target, generated_at=dt.datetime.now(dt.UTC))
    assert target.read_bytes().startswith(b"%PDF")


async def test_emergency_export(
    app: FastAPI, admin: AsyncClient, reader: AsyncClient, tmp_path: Path
) -> None:
    await _fill(admin)
    body = {
        "login_password": PASSWORD,
        "passphrase": PASSPHRASE,
        "passphrase_repeat": PASSPHRASE,
    }
    assert (await _post(reader, "/emergency-export", body)).status_code == 403
    # Admin ohne Recht „Passwörter abrufen“
    assert (await _post(admin, "/emergency-export", body)).status_code == 403
    await _grant(app, "chef")
    wrong = await _post(admin, "/emergency-export", body | {"login_password": "falsch-falsch"})
    assert wrong.status_code == 403
    for bad in (
        {"passphrase_repeat": PASSPHRASE + "x"},
        {"passphrase": "kurz", "passphrase_repeat": "kurz"},
        {"passphrase": PASSWORD, "passphrase_repeat": PASSWORD},
        {"passphrase": "aaaaaaaaaaaaaaa", "passphrase_repeat": "aaaaaaaaaaaaaaa"},
    ):
        response = await _post(admin, "/emergency-export", body | bad)
        assert response.status_code == 422, (bad, response.text)

    response = await _post(admin, "/emergency-export", body)
    assert response.status_code == 200, response.text
    assert response.headers["content-type"] == "application/x-7z-compressed"
    assert response.headers["cache-control"] == "no-store"
    assert "nexora-notfall-" in response.headers["content-disposition"]
    archive = response.content
    assert b"Root-Geheim" not in archive
    files = _unpack(archive, PASSPHRASE, tmp_path)
    assert set(files) == {"LIESMICH.txt", "Nexora-Notfallhandbuch.pdf", "nexora-notfall.json"}
    assert files["Nexora-Notfallhandbuch.pdf"].startswith(b"%PDF")
    payload = json.loads(files["nexora-notfall.json"])
    root = next(a for a in payload["zugaenge"] if a["name"] == "root host01")
    assert root["geheimnisse"] == {"Passwort": "Root-Geheim-77"}
    lic = next(r for r in payload["dokumentation"] if r["titel"] == "Windows 11 Pro")
    assert lic["felder"]["Lizenzschlüssel"] == "AAAAA-BBBBB-CCCCC"
    assert lic["felder"]["Installiert auf"] == "host01"

    async with app.state.session_factory() as db:
        events = list((await db.execute(select(AuditEvent))).scalars())
    actions = [e.action for e in events]
    assert "emergency.exported" in actions and "emergency.export_denied" in actions
    assert "Root-Geheim" not in json.dumps([e.details for e in events])
    assert PASSPHRASE not in json.dumps([e.details for e in events])
