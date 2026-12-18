"""Notfallexport: Gesamtdokumentation mit allen Geheimnissen als verschlüsseltes 7z-Archiv.

Zweck: Fällt der Proxmox-Host aus, auf dem Nexora (und ggf. der Passwortmanager) läuft,
braucht es eine Kopie der Zugangsdaten außerhalb. Der Klartext entsteht nur im
Arbeitsspeicher und verlässt den Server ausschließlich AES-256-verschlüsselt.
"""

from __future__ import annotations

import io
import json
from datetime import datetime
from typing import Any

from anyio import to_thread
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from nexora import __version__
from nexora.core import clock
from nexora.core.errors import ForbiddenError, ValidationFailed
from nexora.db.models import AccessRef, Asset, Network, Site, User
from nexora.emergency import sevenzip
from nexora.knowledge import fields as fdef
from nexora.reports import data as report_data
from nexora.reports import pdf
from nexora.security import passwords
from nexora.services import audit, knowledge
from nexora.services.secrets import SecretStore

README = """Nexora – Notfallhandbuch
========================

Erstellt: {stamp} (Nexora {version})

Inhalt
- Nexora-Notfallhandbuch.pdf: Gesamtdokumentation MIT allen Passwörtern und Geheimnissen
- nexora-notfall.json: dieselben Angaben maschinenlesbar

Dieses Archiv ist mit AES-256 verschlüsselt (auch die Dateinamen). Öffnen mit
7-Zip (Windows), NanaZip, Keka (macOS) oder p7zip (Linux: 7z x Datei.7z).

Sicherheit
- Entpackte Dateien nicht dauerhaft unverschlüsselt speichern und nicht versenden.
- Archiv offline aufbewahren (USB-Stick im Safe, Ausdruck an sicherem Ort) und
  nach Änderungen an Zugangsdaten neu erzeugen.
- Die Passphrase getrennt vom Archiv aufbewahren.
"""


def _check_passphrase(passphrase: str, repeat: str, user: User) -> None:
    if passphrase != repeat:
        raise ValidationFailed("Die beiden Passphrasen stimmen nicht überein.")
    if not sevenzip.MIN_PASSPHRASE <= len(passphrase) <= sevenzip.MAX_PASSPHRASE:
        raise ValidationFailed(
            f"Die Passphrase muss {sevenzip.MIN_PASSPHRASE} bis {sevenzip.MAX_PASSPHRASE} "
            "Zeichen lang sein."
        )
    try:
        passwords.validate_password(passphrase, user.username)
    except passwords.PasswordPolicyError as exc:
        raise ValidationFailed(str(exc).replace("Passwort", "Passphrase")) from None
    if passwords.verify_password(user.password_hash, passphrase)[0]:
        raise ValidationFailed("Bitte nicht dasselbe Passwort wie für die Anmeldung verwenden.")


async def _json_payload(db: AsyncSession, store: SecretStore, stamp: datetime) -> dict[str, Any]:
    sites = {s.id: s.name for s in (await db.execute(select(Site))).scalars()}
    assets = list((await db.execute(select(Asset).order_by(Asset.name))).scalars())
    names = {a.id: a.name for a in assets}
    extras = await report_data.reveal_access(db, store)
    access = list((await db.execute(select(AccessRef).order_by(AccessRef.name))).scalars())
    records = []
    for view in await knowledge.list_records(db, knowledge.RecordFilter()):
        values: dict[str, Any] = {}
        for field in fdef.load(view.template.fields):
            if field.type == "secret":
                if field.key in view.secret_keys:
                    values[field.label] = await knowledge.read_secret(
                        db, view.record, field.key, store
                    )
                continue
            raw = view.record.values.get(field.key)
            if raw is not None:
                values[field.label] = report_data.format_value(field, raw, view.links)
        records.append(
            {
                "vorlage": view.template.name,
                "titel": view.record.title,
                "standort": view.site.name if view.site else None,
                "wichtig": view.record.pinned,
                "felder": values,
            }
        )
    return {
        "erstellt": stamp.isoformat(),
        "nexora": __version__,
        "standorte": sorted(sites.values()),
        "netze": [
            {
                "name": n.name,
                "standort": sites.get(n.site_id) if n.site_id else None,
                "art": n.kind,
                "netz": str(n.cidr),
                "ipv6": str(n.ipv6_prefix) if n.ipv6_prefix else None,
                "vlan": n.vlan_id,
                "gateway": str(n.gateway) if n.gateway else None,
                "dns": [str(d) for d in n.dns_servers or []],
                "dns_suffix": n.dns_suffix,
                "dhcp": n.dhcp_range,
            }
            for n in (await db.execute(select(Network).order_by(Network.cidr))).scalars()
        ],
        "assets": [
            {
                "name": a.name,
                "typ": a.asset_type.value,
                "funktion": a.role,
                "standort": sites.get(a.site_id) if a.site_id else None,
                "hostname": a.hostname,
                "laeuft_auf": names.get(a.parent_id) if a.parent_id else None,
                "verbunden_mit": names.get(a.connected_to_id) if a.connected_to_id else None,
            }
            for a in assets
        ],
        "zugaenge": [
            {
                "name": r.name,
                "kategorie": r.category,
                "asset": names.get(r.asset_id) if r.asset_id else None,
                "benutzer": r.username,
                "adresse": r.url,
                "ablage": r.storage_location,
                "notizen": r.notes,
                "geheimnisse": dict(extras.get(r.id, [])),
            }
            for r in access
        ],
        "dokumentation": records,
    }


async def build(
    db: AsyncSession,
    actor: User,
    store: SecretStore,
    *,
    login_password: str,
    passphrase: str,
    passphrase_repeat: str,
) -> tuple[str, bytes]:
    """Erzeugt das Archiv; Rückgabe (Dateiname, Inhalt)."""
    if not actor.can_reveal_secrets:
        raise ForbiddenError("Dir fehlt das Recht, Passwörter abzurufen.")
    ok, _ = passwords.verify_password(actor.password_hash, login_password)
    if not ok:
        await audit.record(
            db,
            "emergency.export_denied",
            actor=actor,
            object_type="system",
            object_id="emergency",
            details={"reason": "password"},
        )
        await db.commit()
        raise ForbiddenError("Das Anmeldepasswort stimmt nicht.")
    _check_passphrase(passphrase, passphrase_repeat, actor)

    stamp = clock.utcnow()
    content = await report_data.collect(db, store=store)
    content.title = "Notfallhandbuch – Gesamtdokumentation"
    payload = await _json_payload(db, store, stamp)
    counts = {
        "assets": len(payload["assets"]),
        "zugaenge": len(payload["zugaenge"]),
        "eintraege": len(payload["dokumentation"]),
    }

    def produce() -> bytes:
        buffer = io.BytesIO()
        pdf.render(content, buffer, generated_at=stamp)
        files = [
            (
                "LIESMICH.txt",
                README.format(stamp=f"{stamp:%d.%m.%Y %H:%M} UTC", version=__version__).encode(),
            ),
            ("Nexora-Notfallhandbuch.pdf", buffer.getvalue()),
            ("nexora-notfall.json", json.dumps(payload, ensure_ascii=False, indent=2).encode()),
        ]
        return sevenzip.build(files, passphrase)

    archive = await to_thread.run_sync(produce)
    await audit.record(
        db,
        "emergency.exported",
        actor=actor,
        object_type="system",
        object_id="emergency",
        details={**counts, "bytes": len(archive)},
    )
    return f"nexora-notfall-{stamp:%Y%m%d-%H%M}.7z", archive
