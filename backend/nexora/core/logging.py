"""Strukturiertes Logging mit Redaktion sensibler Daten.

Alle Logeinträge laufen durch :class:`RedactingFilter`, bevor sie formatiert
werden. Der Filter entfernt Werte unter sensiblen Feldnamen und maskiert
bekannte Geheimnis-Muster im Nachrichtentext (Passwörter in URLs,
Bearer-Tokens, private Schlüssel, Proxmox-API-Tokens).
"""

from __future__ import annotations

import contextvars
import json
import logging
import re
import sys
from datetime import UTC, datetime
from typing import Any, Final

from nexora.core.config import LoggingSettings

REDACTED: Final = "***"

request_id_var: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "request_id", default=None
)

_SENSITIVE_KEY = re.compile(
    r"(pass(word|wd|phrase)?|secret|token|api[_-]?key|authorization|cookie|"
    r"private[_-]?key|credential|session)",
    re.IGNORECASE,
)

_PATTERNS: Final[tuple[tuple[re.Pattern[str], str], ...]] = (
    # Private Schlüssel (PEM/OpenSSH), auch mehrzeilig
    (
        re.compile(
            r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----", re.DOTALL
        ),
        "-----PRIVATE KEY " + REDACTED + "-----",
    ),
    # Benutzer:Passwort in URLs
    (
        re.compile(r"(?P<pre>[a-z][a-z0-9+.-]*://[^\s:/@]+:)[^\s@/]+(?=@)", re.IGNORECASE),
        r"\g<pre>" + REDACTED,
    ),
    # Bearer-Tokens
    (re.compile(r"(?P<pre>\bBearer\s+)[A-Za-z0-9._~+/=-]+", re.IGNORECASE), r"\g<pre>" + REDACTED),
    # Proxmox-API-Token: PVEAPIToken=user@realm!name=uuid
    (re.compile(r"(?P<pre>PVEAPIToken=[^=\s]+=)[0-9a-f-]+", re.IGNORECASE), r"\g<pre>" + REDACTED),
    # key=value bzw. key: value mit sensiblen Schlüsselnamen
    (
        re.compile(
            r"(?P<pre>\b(?:password|passwd|secret|token|api[_-]?key)\b\s*[=:]\s*)"
            r"(?P<q>[\"']?)[^\s\"',;&]+(?P=q)",
            re.IGNORECASE,
        ),
        r"\g<pre>" + REDACTED,
    ),
)

# Attribute, die jedes LogRecord besitzt und die nicht als Zusatzfelder gelten.
_STANDARD_ATTRS: Final = frozenset(
    logging.LogRecord("x", 0, "x", 0, "x", None, None).__dict__.keys()
    | {"message", "asctime", "taskName"}
)


# Von uvicorn gesetzte Terminalvariante der Nachricht (ANSI-Farben) – im Journal unnötig.
_DROPPED_ATTRS: Final = frozenset({"color_message"})


def redact_text(text: str) -> str:
    for pattern, replacement in _PATTERNS:
        text = pattern.sub(replacement, text)
    return text


def redact_value(key: str, value: Any) -> Any:
    if _SENSITIVE_KEY.search(key):
        return REDACTED
    if isinstance(value, str):
        return redact_text(value)
    if isinstance(value, dict):
        return {str(k): redact_value(str(k), v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [redact_value(key, v) for v in value]
    return value


class RedactingFilter(logging.Filter):
    """Maskiert Geheimnisse in Nachricht, Argumenten und Zusatzfeldern."""

    def filter(self, record: logging.LogRecord) -> bool:
        message = record.getMessage()
        record.msg = redact_text(message)
        record.args = None
        for key in list(record.__dict__):
            if key not in _STANDARD_ATTRS:
                record.__dict__[key] = redact_value(key, record.__dict__[key])
        if record.exc_info and not record.exc_text:
            record.exc_text = logging.Formatter().formatException(record.exc_info)
        if record.exc_text:
            record.exc_text = redact_text(record.exc_text)
        return True


class RequestIdFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        if not hasattr(record, "request_id"):
            record.request_id = request_id_var.get()
        return True


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        entry: dict[str, Any] = {
            "ts": datetime.fromtimestamp(record.created, tz=UTC).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
        }
        for key, value in record.__dict__.items():
            if key not in _STANDARD_ATTRS and key not in _DROPPED_ATTRS and value is not None:
                entry[key] = value
        if record.exc_text:
            entry["exc"] = record.exc_text
        return json.dumps(entry, ensure_ascii=False, default=str)


class TextFormatter(logging.Formatter):
    def __init__(self) -> None:
        super().__init__("%(asctime)s %(levelname)-8s %(name)s [%(request_id)s] %(message)s")


def configure_logging(settings: LoggingSettings) -> None:
    """Richtet das Root-Logging ein.

    Ausgabe auf stderr, damit stdout für Befehlsausgaben frei bleibt; systemd
    übernimmt beide Ströme ins Journal.
    """
    handler = logging.StreamHandler(sys.stderr)
    handler.addFilter(RequestIdFilter())
    handler.addFilter(RedactingFilter())
    handler.setFormatter(JsonFormatter() if settings.format == "json" else TextFormatter())

    root = logging.getLogger()
    for existing in list(root.handlers):
        root.removeHandler(existing)
    root.addHandler(handler)
    root.setLevel(settings.level)

    # Uvicorn-Logger über den Root-Handler leiten, damit Redaktion und Format gelten.
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        logger = logging.getLogger(name)
        logger.handlers.clear()
        logger.propagate = True
    # SQL-Statements nie im Klartext loggen (könnten Werte enthalten).
    logging.getLogger("sqlalchemy.engine").setLevel(logging.WARNING)
    # Alembic meldet jeden Plugin-Ladevorgang auf INFO; nur Warnungen sind relevant.
    logging.getLogger("alembic").setLevel(logging.WARNING)
