from __future__ import annotations

import io
import json
import logging

import pytest

from nexora.core.config import LoggingSettings
from nexora.core.logging import REDACTED, configure_logging, redact_text, request_id_var


@pytest.mark.parametrize(
    ("raw", "must_not_contain"),
    [
        ("connect postgresql://admin:Sup3rGeheim@db/x", "Sup3rGeheim"),
        ("Authorization: Bearer eyJhbGciOi.abc.def", "eyJhbGciOi"),
        ("PVEAPIToken=nexora@pve!ro=0e4b1c2d-1111-2222-3333-444455556666", "0e4b1c2d"),
        ("login password=hunter2 ok", "hunter2"),
        ('cfg token: "abc123xyz"', "abc123xyz"),
        (
            "-----BEGIN OPENSSH PRIVATE KEY-----\nAAAAB3NzaC1yc2E\n"
            "-----END OPENSSH PRIVATE KEY-----",
            "AAAAB3NzaC1yc2E",
        ),
    ],
)
def test_redact_text(raw: str, must_not_contain: str) -> None:
    redacted = redact_text(raw)
    assert must_not_contain not in redacted
    assert REDACTED in redacted


def test_redact_text_leaves_normal_text() -> None:
    text = "Discovery für 12 Gäste abgeschlossen"
    assert redact_text(text) == text


def _capture(fmt: str = "json") -> io.StringIO:
    configure_logging(LoggingSettings(level="DEBUG", format=fmt))
    stream = io.StringIO()
    handler = logging.getLogger().handlers[0]
    assert isinstance(handler, logging.StreamHandler)
    handler.setStream(stream)
    return stream


def test_json_log_redacts_message_args_and_extras() -> None:
    stream = _capture()
    token = request_id_var.set("req-12345678")
    try:
        logging.getLogger("t").info(
            "Verbinde mit %s",
            "postgresql://u:pw123@db/x",
            extra={"api_token": "abc", "target": "pve01", "nested": {"password": "x"}},
        )
    finally:
        request_id_var.reset(token)
    entry = json.loads(stream.getvalue())
    assert "pw123" not in entry["msg"]
    assert entry["api_token"] == REDACTED
    assert entry["nested"] == {"password": REDACTED}
    assert entry["target"] == "pve01"
    assert entry["request_id"] == "req-12345678"
    assert entry["level"] == "INFO"


def test_exception_text_is_redacted() -> None:
    stream = _capture()
    try:
        raise RuntimeError("Fehler mit password=geheim")
    except RuntimeError:
        logging.getLogger("t").exception("kaputt")
    entry = json.loads(stream.getvalue())
    assert "geheim" not in entry["exc"]


def test_text_format() -> None:
    stream = _capture("text")
    logging.getLogger("t").warning("Hallo")
    assert "WARNING" in stream.getvalue()
    assert "Hallo" in stream.getvalue()
