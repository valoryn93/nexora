"""Felddefinitionen der Vorlagen und Prüfung der Feldwerte.

Eine Vorlage ist eine Liste von Feldern. Jede Definition wird beim Speichern der Vorlage
streng geprüft; jeder Wert beim Speichern eines Eintrags gegen seine Definition.
"""

from __future__ import annotations

import datetime as dt
import math
import re
import uuid
from dataclasses import dataclass
from typing import Any

from nexora.core.errors import ValidationFailed

FIELD_TYPES = (
    "text",
    "markdown",
    "number",
    "date",
    "select",
    "url",
    "bool",
    "asset",
    "network",
    "site",
    "access",
    "secret",
)
REF_TYPES = ("asset", "network", "site", "access")
KEY_RE = re.compile(r"^[a-z][a-z0-9_]{0,39}$")
MAX_FIELDS = 40
MAX_OPTIONS = 50
MAX_TEXT = 1000
MAX_MARKDOWN = 50_000
MAX_MULTI_REFS = 100
MAX_SECRET = 5000
# Offensichtliche Passwörter in Klartextfeldern (gleiche Zeile: „Passwort: geheim“)
PASSWORD_HINT = re.compile(
    r"\b(pass(wort|word|wd)?|kennwort|pwd|pin|secret|geheimnis)[ \t]*[:=][ \t]*\S",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class Field:
    key: str
    label: str
    type: str
    required: bool = False
    options: tuple[str, ...] = ()
    multiple: bool = False
    expiry: bool = False
    help: str | None = None

    def as_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "key": self.key,
            "label": self.label,
            "type": self.type,
            "required": self.required,
        }
        if self.options:
            data["options"] = list(self.options)
        if self.multiple:
            data["multiple"] = True
        if self.expiry:
            data["expiry"] = True
        if self.help:
            data["help"] = self.help
        return data


def _text(raw: Any, name: str, limit: int, *, required: bool = True) -> str | None:
    if raw is None and not required:
        return None
    if not isinstance(raw, str) or not raw.strip() or len(raw.strip()) > limit:
        raise ValidationFailed(f"{name} muss 1 bis {limit} Zeichen lang sein.")
    return raw.strip()


def parse_fields(raw: Any) -> list[Field]:
    """Prüft die Felddefinitionen einer Vorlage."""
    if not isinstance(raw, list) or not raw:
        raise ValidationFailed("Eine Vorlage braucht mindestens ein Feld.")
    if len(raw) > MAX_FIELDS:
        raise ValidationFailed(f"Höchstens {MAX_FIELDS} Felder je Vorlage.")
    fields: list[Field] = []
    seen: set[str] = set()
    for item in raw:
        if not isinstance(item, dict):
            raise ValidationFailed("Ungültige Felddefinition.")
        unknown = set(item) - {
            "key",
            "label",
            "type",
            "required",
            "options",
            "multiple",
            "expiry",
            "help",
        }
        if unknown:
            raise ValidationFailed(f"Unbekannte Angaben im Feld: {', '.join(sorted(unknown))}.")
        key = item.get("key")
        if not isinstance(key, str) or not KEY_RE.match(key):
            raise ValidationFailed(
                "Feldschlüssel: Kleinbuchstaben, Ziffern und _ (beginnt mit Buchstabe, max. 40)."
            )
        if key in seen:
            raise ValidationFailed(f"Der Feldschlüssel „{key}“ kommt doppelt vor.")
        seen.add(key)
        label = _text(item.get("label"), "Die Feldbezeichnung", 80)
        assert label is not None  # noqa: S101 - required
        kind = item.get("type")
        if kind not in FIELD_TYPES:
            raise ValidationFailed(f"Unbekannter Feldtyp „{kind}“.")
        options: tuple[str, ...] = ()
        if kind == "select":
            raw_options = item.get("options")
            if not isinstance(raw_options, list) or not 1 <= len(raw_options) <= MAX_OPTIONS:
                raise ValidationFailed(f"Auswahlfeld „{label}“ braucht 1 bis {MAX_OPTIONS} Werte.")
            cleaned = [_text(o, "Ein Auswahlwert", 80) for o in raw_options]
            options = tuple(dict.fromkeys(o for o in cleaned if o))
        elif item.get("options"):
            raise ValidationFailed("Auswahlwerte gibt es nur bei Auswahlfeldern.")
        multiple = bool(item.get("multiple", False))
        if multiple and kind != "asset":
            raise ValidationFailed("Mehrfachauswahl gibt es nur bei Verweisen auf Assets.")
        expiry = bool(item.get("expiry", False))
        if expiry and kind != "date":
            raise ValidationFailed("Ablaufwarnung gibt es nur bei Datumsfeldern.")
        required = bool(item.get("required", False))
        if required and kind in ("secret", "bool"):
            raise ValidationFailed("Geheimnis- und Ja/Nein-Felder können nicht Pflicht sein.")
        help_text = _text(item.get("help"), "Der Hilfetext", 200, required=False)
        fields.append(
            Field(key, label, kind, required, options, multiple, expiry, help_text or None)
        )
    return fields


def load(raw: list[dict[str, Any]]) -> list[Field]:
    """Liest gespeicherte (bereits geprüfte) Definitionen."""
    return [
        Field(
            key=f["key"],
            label=f["label"],
            type=f["type"],
            required=bool(f.get("required")),
            options=tuple(f.get("options") or ()),
            multiple=bool(f.get("multiple")),
            expiry=bool(f.get("expiry")),
            help=f.get("help"),
        )
        for f in raw
    ]


def _uuid(raw: Any, label: str) -> str:
    try:
        return str(uuid.UUID(str(raw)))
    except ValueError:
        raise ValidationFailed(f"„{label}“: ungültiger Verweis.") from None


def check_value(field: Field, raw: Any) -> Any:
    """Prüft einen Wert (nicht für Geheimnisse). ``None`` heißt leer."""
    if raw is None or raw == "" or raw == []:
        if field.required:
            raise ValidationFailed(f"„{field.label}“ ist ein Pflichtfeld.")
        return None
    label = field.label
    if field.type in ("text", "markdown"):
        limit = MAX_TEXT if field.type == "text" else MAX_MARKDOWN
        if not isinstance(raw, str) or len(raw) > limit:
            raise ValidationFailed(f"„{label}“: höchstens {limit} Zeichen.")
        if PASSWORD_HINT.search(raw):
            raise ValidationFailed(
                f"„{label}“ scheint ein Passwort im Klartext zu enthalten. Bitte ein "
                "Geheimnisfeld verwenden – dort wird es verschlüsselt gespeichert."
            )
        value = raw.strip() if field.type == "text" else raw
        if not value.strip():
            return check_value(field, None)
        return value
    if field.type == "number":
        if isinstance(raw, bool) or not isinstance(raw, int | float) or not math.isfinite(raw):
            raise ValidationFailed(f"„{label}“ muss eine Zahl sein.")
        if abs(raw) > 1e15:
            raise ValidationFailed(f"„{label}“ ist zu groß.")
        return raw
    if field.type == "date":
        try:
            return dt.date.fromisoformat(str(raw)).isoformat()
        except ValueError:
            raise ValidationFailed(f"„{label}“ muss ein Datum (JJJJ-MM-TT) sein.") from None
    if field.type == "select":
        if raw not in field.options:
            raise ValidationFailed(f"„{label}“: unzulässiger Wert.")
        return raw
    if field.type == "url":
        from nexora.services.docs import check_url

        if not isinstance(raw, str) or len(raw) > 500:
            raise ValidationFailed(f"„{label}“: höchstens 500 Zeichen.")
        return check_url(raw)
    if field.type == "bool":
        if not isinstance(raw, bool):
            raise ValidationFailed(f"„{label}“ muss ja oder nein sein.")
        return raw
    if field.type in REF_TYPES:
        if field.multiple:
            if not isinstance(raw, list) or len(raw) > MAX_MULTI_REFS:
                raise ValidationFailed(f"„{label}“: höchstens {MAX_MULTI_REFS} Verweise.")
            return list(dict.fromkeys(_uuid(r, label) for r in raw))
        return _uuid(raw, label)
    raise ValidationFailed(f"„{label}“ kann hier nicht gespeichert werden.")
