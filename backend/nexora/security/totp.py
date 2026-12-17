"""Zeitbasierte Einmalpasswörter (TOTP, RFC 6238) mit Schutz vor Wiederverwendung."""

from __future__ import annotations

import base64
import io
import time

import pyotp
import segno

DIGITS = 6
INTERVAL = 30
# Toleranz: ein Zeitfenster davor und danach (Uhrabweichung des Smartphones).
VALID_WINDOW = 1


def generate_secret() -> str:
    return pyotp.random_base32(length=32)


def provisioning_uri(secret: str, account: str, issuer: str) -> str:
    return pyotp.TOTP(secret, digits=DIGITS, interval=INTERVAL).provisioning_uri(
        name=account, issuer_name=issuer
    )


def qr_svg_data_uri(uri: str) -> str:
    # Vollständiges SVG-Dokument mit Namensraum: Ohne xmlns zeigt der Browser ein SVG
    # in <img> nicht an (Fehler bis 1.0.0: QR-Code blieb leer).
    buffer = io.BytesIO()
    segno.make(uri, error="m").save(
        buffer,
        kind="svg",
        scale=5,
        border=2,
        dark="#000",
        light="#fff",
        xmldecl=False,
        svgclass=None,
        lineclass=None,
    )
    svg = buffer.getvalue().decode("utf-8")
    return "data:image/svg+xml;base64," + base64.b64encode(svg.encode("utf-8")).decode("ascii")


def verify(
    secret: str, code: str, last_used_step: int | None, now: float | None = None
) -> int | None:
    """Prüft einen Code und gibt den verwendeten Zeitschritt zurück.

    Ein Zeitschritt, der bereits verwendet wurde (oder älter ist), wird abgelehnt,
    damit ein abgefangener Code nicht ein zweites Mal funktioniert.
    """
    normalized = "".join(ch for ch in code if ch.isdigit())
    if len(normalized) != DIGITS:
        return None
    current = int((time.time() if now is None else now) // INTERVAL)
    totp = pyotp.TOTP(secret, digits=DIGITS, interval=INTERVAL)
    for offset in range(-VALID_WINDOW, VALID_WINDOW + 1):
        step = current + offset
        if last_used_step is not None and step <= last_used_step:
            continue
        if totp.verify(normalized, for_time=step * INTERVAL, valid_window=0):
            return step
    return None
