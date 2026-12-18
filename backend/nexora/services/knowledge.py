"""Standorte, Vorlagen und Einträge (frei definierbare Dokumentation).

Geheimnisfelder werden nie in ``doc_record.values`` gespeichert, sondern einzeln im
Secret-Speicher (AES-256-GCM). Abrufen dürfen sie nur Benutzer mit dem Recht
„Passwörter abrufen“; jeder Abruf steht ohne Wert im Audit-Log.
"""

from __future__ import annotations

import datetime as dt
import re
import unicodedata
import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy import Text, cast, func, literal_column, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from nexora.core import clock
from nexora.core.errors import (
    ConflictError,
    ForbiddenError,
    NotFoundError,
    ValidationFailed,
    VersionConflict,
)
from nexora.db.models import (
    AccessRef,
    Asset,
    DocRecord,
    DocRecordSecret,
    DocTemplate,
    Network,
    Site,
    User,
)
from nexora.knowledge import fields as fdef
from nexora.services import audit
from nexora.services.secrets import SecretStore

SECRET_PURPOSE = "doc_record.secret"  # noqa: S105 - Zweck (AAD), kein Passwort
EXPIRY_WARN_DAYS = 30
MAX_RECORDS_PER_PAGE = 500

# ------------------------------------------------------------------ Standorte


async def list_sites(db: AsyncSession) -> list[tuple[Site, int, int]]:
    assets = (
        select(func.count(Asset.id)).where(Asset.site_id == Site.id).correlate(Site)
    ).scalar_subquery()
    networks = (
        select(func.count(Network.id)).where(Network.site_id == Site.id).correlate(Site)
    ).scalar_subquery()
    rows = await db.execute(select(Site, assets, networks).order_by(Site.name))
    return [(s, int(a), int(n)) for s, a, n in rows.all()]


async def get_site(db: AsyncSession, site_id: uuid.UUID, *, for_update: bool = False) -> Site:
    site = await db.get(Site, site_id, with_for_update=for_update)
    if site is None:
        raise NotFoundError("Den Standort gibt es nicht.")
    return site


async def ensure_site(db: AsyncSession, site_id: uuid.UUID | None) -> None:
    if site_id is not None:
        await get_site(db, site_id)


async def _flush_unique(db: AsyncSession, message: str) -> None:
    try:
        async with db.begin_nested():
            await db.flush()
    except IntegrityError:
        raise ConflictError(message) from None


async def create_site(db: AsyncSession, data: dict[str, Any], actor: User) -> Site:
    site = Site(**data)
    db.add(site)
    await _flush_unique(db, "Einen Standort mit diesem Namen gibt es schon.")
    await audit.record(
        db,
        "site.created",
        actor=actor,
        object_type="site",
        object_id=site.id,
        details={"name": site.name},
    )
    await db.refresh(site)
    return site


async def update_site(
    db: AsyncSession, site: Site, data: dict[str, Any], *, expected_version: int, actor: User
) -> Site:
    if site.version != expected_version:
        raise VersionConflict()
    changed = [k for k, v in data.items() if getattr(site, k) != v]
    if not changed:
        return site
    for key in changed:
        setattr(site, key, data[key])
    site.version += 1
    await _flush_unique(db, "Einen Standort mit diesem Namen gibt es schon.")
    await audit.record(
        db,
        "site.updated",
        actor=actor,
        object_type="site",
        object_id=site.id,
        details={"fields": changed},
    )
    await db.refresh(site)
    return site


async def delete_site(db: AsyncSession, site: Site, actor: User) -> None:
    await audit.record(
        db,
        "site.deleted",
        actor=actor,
        object_type="site",
        object_id=site.id,
        details={"name": site.name},
    )
    await db.delete(site)
    await db.flush()


# ------------------------------------------------------------------ Vorlagen


def slugify(name: str) -> str:
    text = name.lower().replace("ä", "ae").replace("ö", "oe").replace("ü", "ue")
    text = text.replace("ß", "ss")
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    text = re.sub(r"[^a-z0-9]+", "_", text).strip("_")
    if not text or not text[0].isalpha():
        text = "vorlage_" + text
    return text[:32].strip("_") or "vorlage"


async def list_templates(db: AsyncSession) -> list[tuple[DocTemplate, int]]:
    count = (
        select(func.count(DocRecord.id))
        .where(DocRecord.template_id == DocTemplate.id)
        .correlate(DocTemplate)
        .scalar_subquery()
    )
    rows = await db.execute(
        select(DocTemplate, count).order_by(DocTemplate.position, DocTemplate.name)
    )
    return [(t, int(c)) for t, c in rows.all()]


async def get_template(
    db: AsyncSession, template_id: uuid.UUID, *, for_update: bool = False
) -> DocTemplate:
    template = await db.get(DocTemplate, template_id, with_for_update=for_update)
    if template is None:
        raise NotFoundError("Die Vorlage gibt es nicht.")
    return template


async def _record_count(db: AsyncSession, template_id: uuid.UUID) -> int:
    return int(
        await db.scalar(
            select(func.count(DocRecord.id)).where(DocRecord.template_id == template_id)
        )
        or 0
    )


async def create_template(db: AsyncSession, data: dict[str, Any], actor: User) -> DocTemplate:
    parsed = fdef.parse_fields(data["fields"])
    base = slugify(data["name"])
    key = base
    taken = set((await db.execute(select(DocTemplate.key))).scalars())
    suffix = 2
    while key in taken:
        key = f"{base[:36]}_{suffix}"
        suffix += 1
    template = DocTemplate(
        key=key,
        name=data["name"],
        description=data.get("description"),
        icon=data.get("icon") or "doc",
        fields=[f.as_dict() for f in parsed],
        position=data.get("position", 100),
    )
    db.add(template)
    await _flush_unique(db, "Eine Vorlage mit diesem Namen gibt es schon.")
    await audit.record(
        db,
        "doc_template.created",
        actor=actor,
        object_type="doc_template",
        object_id=template.id,
        details={"name": template.name, "fields": len(parsed)},
    )
    await db.refresh(template)
    return template


async def update_template(
    db: AsyncSession,
    template: DocTemplate,
    data: dict[str, Any],
    *,
    expected_version: int,
    actor: User,
    store: SecretStore,
) -> DocTemplate:
    if template.version != expected_version:
        raise VersionConflict()
    changed: list[str] = []
    removed: list[fdef.Field] = []
    if "fields" in data:
        new = fdef.parse_fields(data["fields"])
        old = {f.key: f for f in fdef.load(template.fields)}
        has_records = await _record_count(db, template.id) > 0
        for field in new:
            before = old.get(field.key)
            if before and before.type != field.type and has_records:
                raise ValidationFailed(
                    f"Der Typ von „{before.label}“ lässt sich nicht ändern, solange es Einträge "
                    "gibt. Lege stattdessen ein neues Feld an."
                )
        keys = {f.key for f in new}
        removed = [f for f in old.values() if f.key not in keys]
        dumped = [f.as_dict() for f in new]
        if dumped != template.fields:
            template.fields = dumped
            changed.append("fields")
    for key in ("name", "description", "icon", "position"):
        if key in data and getattr(template, key) != data[key]:
            setattr(template, key, data[key])
            changed.append(key)
    if not changed:
        return template
    template.version += 1
    await _flush_unique(db, "Eine Vorlage mit diesem Namen gibt es schon.")
    if removed:
        await _drop_fields(db, template.id, removed, store)
    await audit.record(
        db,
        "doc_template.updated",
        actor=actor,
        object_type="doc_template",
        object_id=template.id,
        details={"fields": changed, "removed": [f.key for f in removed]},
    )
    await db.refresh(template)
    return template


async def _drop_fields(
    db: AsyncSession, template_id: uuid.UUID, removed: list[fdef.Field], store: SecretStore
) -> None:
    """Entfernt Werte und Geheimnisse gelöschter Felder aus allen Einträgen."""
    keys = [f.key for f in removed]
    records = (
        await db.execute(select(DocRecord).where(DocRecord.template_id == template_id))
    ).scalars()
    for record in records:
        if any(k in record.values for k in keys):
            record.values = {k: v for k, v in record.values.items() if k not in keys}
    secrets = (
        (
            await db.execute(
                select(DocRecordSecret)
                .join(DocRecord, DocRecord.id == DocRecordSecret.record_id)
                .where(DocRecord.template_id == template_id, DocRecordSecret.field_key.in_(keys))
            )
        )
        .scalars()
        .all()
    )
    for entry in secrets:
        await store.delete(db, entry.secret_id)
    await db.flush()


async def delete_template(db: AsyncSession, template: DocTemplate, actor: User) -> None:
    if await _record_count(db, template.id):
        raise ConflictError("Die Vorlage hat noch Einträge. Lösche zuerst die Einträge.")
    await audit.record(
        db,
        "doc_template.deleted",
        actor=actor,
        object_type="doc_template",
        object_id=template.id,
        details={"name": template.name},
    )
    await db.delete(template)
    await db.flush()


# ------------------------------------------------------------------ Einträge


@dataclass
class RecordView:
    record: DocRecord
    template: DocTemplate
    site: Site | None
    secret_keys: list[str]
    links: dict[str, dict[str, str]]


_REF_MODELS: dict[str, Any] = {
    "asset": Asset,
    "network": Network,
    "site": Site,
    "access": AccessRef,
}


def _ref_ids(fields: list[fdef.Field], values: dict[str, Any]) -> dict[str, set[uuid.UUID]]:
    wanted: dict[str, set[uuid.UUID]] = {}
    for field in fields:
        if field.type not in fdef.REF_TYPES or values.get(field.key) is None:
            continue
        raw = values[field.key]
        for item in raw if isinstance(raw, list) else [raw]:
            try:
                wanted.setdefault(field.type, set()).add(uuid.UUID(str(item)))
            except ValueError:
                continue
    return wanted


async def resolve_links(
    db: AsyncSession, wanted: dict[str, set[uuid.UUID]]
) -> dict[str, dict[str, str]]:
    """Namen der verwiesenen Objekte; fehlende (gelöschte) erscheinen nicht."""
    links: dict[str, dict[str, str]] = {}
    for kind, ids in wanted.items():
        if not ids:
            continue
        model = _REF_MODELS[kind]
        rows = await db.execute(select(model.id, model.name).where(model.id.in_(ids)))
        for ref_id, name in rows.all():
            links[str(ref_id)] = {"kind": kind, "name": name}
    return links


async def _check_values(
    db: AsyncSession, template: DocTemplate, raw: dict[str, Any]
) -> dict[str, Any]:
    fields = fdef.load(template.fields)
    by_key = {f.key: f for f in fields}
    unknown = [k for k in raw if k not in by_key or by_key[k].type == "secret"]
    if unknown:
        raise ValidationFailed(f"Unbekannte Felder: {', '.join(sorted(unknown))}.")
    values: dict[str, Any] = {}
    for field in fields:
        if field.type == "secret":
            continue
        value = fdef.check_value(field, raw.get(field.key))
        if value is not None:
            values[field.key] = value
    wanted = _ref_ids(fields, values)
    found = await resolve_links(db, wanted)
    missing = [str(i) for ids in wanted.values() for i in ids if str(i) not in found]
    if missing:
        raise ValidationFailed("Ein Verweis zeigt auf ein Objekt, das es nicht gibt.")
    return values


def _secret_fields(template: DocTemplate) -> dict[str, fdef.Field]:
    return {f.key: f for f in fdef.load(template.fields) if f.type == "secret"}


def _check_secret_input(template: DocTemplate, secrets: dict[str, str | None]) -> None:
    allowed = _secret_fields(template)
    unknown = [k for k in secrets if k not in allowed]
    if unknown:
        raise ValidationFailed(f"Unbekannte Geheimnisfelder: {', '.join(sorted(unknown))}.")
    for key, value in secrets.items():
        if value is not None and not 1 <= len(value) <= fdef.MAX_SECRET:
            raise ValidationFailed(
                f"„{allowed[key].label}“ muss 1 bis {fdef.MAX_SECRET} Zeichen lang sein."
            )


async def _secret_rows(db: AsyncSession, record_id: uuid.UUID) -> dict[str, DocRecordSecret]:
    rows = await db.execute(select(DocRecordSecret).where(DocRecordSecret.record_id == record_id))
    return {r.field_key: r for r in rows.scalars()}


async def _apply_secrets(
    db: AsyncSession,
    record: DocRecord,
    secrets: dict[str, str | None],
    store: SecretStore,
) -> list[str]:
    existing = await _secret_rows(db, record.id)
    changed: list[str] = []
    for key, value in secrets.items():
        old = existing.get(key)
        if value is None:
            if old is not None:
                await store.delete(db, old.secret_id)  # Zeile folgt per CASCADE
                changed.append(key)
            continue
        secret = await store.create(db, SECRET_PURPOSE, value)
        if old is not None:
            old_secret = old.secret_id
            old.secret_id = secret.id
            await db.flush()
            await store.delete(db, old_secret)
        else:
            db.add(DocRecordSecret(record_id=record.id, field_key=key, secret_id=secret.id))
        changed.append(key)
    await db.flush()
    return changed


async def view(db: AsyncSession, record: DocRecord) -> RecordView:
    template = await get_template(db, record.template_id)
    site = await db.get(Site, record.site_id) if record.site_id else None
    secrets = await _secret_rows(db, record.id)
    allowed = _secret_fields(template)
    links = await resolve_links(db, _ref_ids(fdef.load(template.fields), record.values))
    return RecordView(record, template, site, sorted(k for k in secrets if k in allowed), links)


@dataclass
class RecordFilter:
    template_id: uuid.UUID | None = None
    site_id: uuid.UUID | None = None
    pinned: bool | None = None
    q: str | None = None
    asset_id: uuid.UUID | None = None


async def list_records(db: AsyncSession, flt: RecordFilter) -> list[RecordView]:
    query = select(DocRecord)
    if flt.template_id is not None:
        query = query.where(DocRecord.template_id == flt.template_id)
    if flt.site_id is not None:
        query = query.where(DocRecord.site_id == flt.site_id)
    if flt.pinned is not None:
        query = query.where(DocRecord.pinned.is_(flt.pinned))
    if flt.q:
        from nexora.services.search import like_pattern

        pattern = like_pattern(flt.q)
        query = query.where(or_(DocRecord.title.ilike(pattern), values_text().ilike(pattern)))
    if flt.asset_id is not None:
        # Verweise auf das Asset in irgendeinem Feld (einzeln oder in Listen)
        query = query.where(values_text().ilike(f"%{flt.asset_id}%"))
    rows = (
        (await db.execute(query.order_by(DocRecord.title).limit(MAX_RECORDS_PER_PAGE)))
        .scalars()
        .all()
    )
    return [await view(db, r) for r in rows]


def values_text() -> Any:
    """Nur die Werte (nicht die Feldschlüssel) als Text, für die Suche."""
    return cast(
        func.jsonb_path_query_array(DocRecord.values, literal_column("'$.*'::jsonpath")), Text
    )


async def get_record(
    db: AsyncSession, record_id: uuid.UUID, *, for_update: bool = False
) -> DocRecord:
    record = await db.get(DocRecord, record_id, with_for_update=for_update)
    if record is None:
        raise NotFoundError("Den Eintrag gibt es nicht.")
    return record


async def create_record(
    db: AsyncSession, data: dict[str, Any], actor: User, store: SecretStore
) -> DocRecord:
    template = await get_template(db, data["template_id"])
    await ensure_site(db, data.get("site_id"))
    values = await _check_values(db, template, data.get("values") or {})
    secrets = {k: v for k, v in (data.get("secrets") or {}).items() if v is not None}
    _check_secret_input(template, secrets)
    record = DocRecord(
        template_id=template.id,
        title=data["title"],
        site_id=data.get("site_id"),
        values=values,
        pinned=bool(data.get("pinned", False)),
        updated_by=actor.id,
    )
    db.add(record)
    await db.flush()
    await _apply_secrets(db, record, secrets, store)
    await audit.record(
        db,
        "doc_record.created",
        actor=actor,
        object_type="doc_record",
        object_id=record.id,
        details={"template": template.key, "title": record.title, "secrets": sorted(secrets)},
    )
    await db.refresh(record)
    return record


async def update_record(
    db: AsyncSession,
    record: DocRecord,
    data: dict[str, Any],
    *,
    expected_version: int,
    actor: User,
    store: SecretStore,
) -> DocRecord:
    if record.version != expected_version:
        raise VersionConflict()
    template = await get_template(db, record.template_id)
    changed: list[str] = []
    if "site_id" in data:
        await ensure_site(db, data["site_id"])
    if "values" in data:
        values = await _check_values(db, template, data["values"] or {})
        if values != record.values:
            record.values = values
            changed.append("values")
    for key in ("title", "site_id", "pinned"):
        if key in data and getattr(record, key) != data[key]:
            setattr(record, key, data[key])
            changed.append(key)
    secrets = data.get("secrets") or {}
    _check_secret_input(template, secrets)
    secret_changes = await _apply_secrets(db, record, secrets, store) if secrets else []
    if not changed and not secret_changes:
        return record
    record.version += 1
    record.updated_by = actor.id
    await db.flush()
    await audit.record(
        db,
        "doc_record.updated",
        actor=actor,
        object_type="doc_record",
        object_id=record.id,
        details={"fields": changed, "secrets": secret_changes},
    )
    await db.refresh(record)
    return record


async def delete_record(
    db: AsyncSession, record: DocRecord, actor: User, store: SecretStore
) -> None:
    secrets = await _secret_rows(db, record.id)
    await audit.record(
        db,
        "doc_record.deleted",
        actor=actor,
        object_type="doc_record",
        object_id=record.id,
        details={"title": record.title},
    )
    await db.delete(record)
    await db.flush()
    for entry in secrets.values():
        await store.delete(db, entry.secret_id)


async def read_secret(
    db: AsyncSession, record: DocRecord, key: str, store: SecretStore
) -> str | None:
    entry = (await _secret_rows(db, record.id)).get(key)
    if entry is None:
        return None
    return await store.read(db, entry.secret_id, SECRET_PURPOSE)


async def reveal_secret(
    db: AsyncSession, record: DocRecord, key: str, actor: User, store: SecretStore
) -> str:
    if not actor.can_reveal_secrets:
        raise ForbiddenError("Dir fehlt das Recht, Passwörter abzurufen.")
    value = await read_secret(db, record, key, store)
    if value is None:
        raise NotFoundError("Für dieses Feld ist nichts hinterlegt.")
    await audit.record(
        db,
        "doc_record.secret_revealed",
        actor=actor,
        object_type="doc_record",
        object_id=record.id,
        details={"title": record.title, "field": key},
    )
    return value


WIFI_SECURITY = {"WPA3": "SAE", "WPA2/WPA3": "WPA", "WPA2": "WPA", "Offen": "nopass"}


def wifi_payload(ssid: str, password: str | None, security: str | None, hidden: bool) -> str:
    """Inhalt des WLAN-QR-Codes (Format „WIFI:“, das Android und iOS lesen)."""

    def esc(value: str) -> str:
        return re.sub(r"([\\;,:\"])", r"\\\1", value)

    kind = WIFI_SECURITY.get(security or "", "WPA")
    if not password:
        kind = "nopass"
    parts = [f"T:{kind}", f"S:{esc(ssid)}"]
    if kind != "nopass" and password:
        parts.append(f"P:{esc(password)}")
    if hidden:
        parts.append("H:true")
    return "WIFI:" + ";".join(parts) + ";;"


async def wifi_qr(db: AsyncSession, record: DocRecord, actor: User, store: SecretStore) -> str:
    """SVG-QR-Code zum Verbinden mit einem WLAN (enthält das Kennwort)."""
    import io

    import segno

    template = await get_template(db, record.template_id)
    if template.key != "wlan":
        raise ValidationFailed("QR-Codes gibt es nur für WLAN-Einträge.")
    if not actor.can_reveal_secrets:
        raise ForbiddenError("Dir fehlt das Recht, Passwörter abzurufen.")
    ssid = record.values.get("ssid")
    if not isinstance(ssid, str) or not ssid:
        raise ValidationFailed("Der Eintrag hat keine SSID.")
    password = await read_secret(db, record, "kennwort", store)
    payload = wifi_payload(
        ssid, password, record.values.get("sicherheit"), bool(record.values.get("versteckt"))
    )
    out = io.BytesIO()
    segno.make(payload, error="m").save(out, kind="svg", scale=6, border=2, xmldecl=False)
    await audit.record(
        db,
        "doc_record.wifi_qr",
        actor=actor,
        object_type="doc_record",
        object_id=record.id,
        details={"title": record.title},
    )
    return out.getvalue().decode()


# ------------------------------------------------------------------ Ablaufdaten


@dataclass(frozen=True)
class Expiry:
    record_id: uuid.UUID
    title: str
    template: str
    field: str
    due: dt.date
    overdue: bool


async def expiries(db: AsyncSession, within_days: int = EXPIRY_WARN_DAYS) -> list[Expiry]:
    today = clock.utcnow().date()
    limit = today + dt.timedelta(days=within_days)
    result: list[Expiry] = []
    templates = {t.id: t for t in (await db.execute(select(DocTemplate))).scalars()}
    watched = {tid: [f for f in fdef.load(t.fields) if f.expiry] for tid, t in templates.items()}
    ids = [tid for tid, fs in watched.items() if fs]
    if not ids:
        return result
    records = (await db.execute(select(DocRecord).where(DocRecord.template_id.in_(ids)))).scalars()
    for record in records:
        for field in watched[record.template_id]:
            raw = record.values.get(field.key)
            try:
                due = dt.date.fromisoformat(str(raw)) if raw else None
            except ValueError:
                continue
            if due is not None and due <= limit:
                result.append(
                    Expiry(
                        record.id,
                        record.title,
                        templates[record.template_id].name,
                        field.label,
                        due,
                        due < today,
                    )
                )
    return sorted(result, key=lambda e: e.due)
