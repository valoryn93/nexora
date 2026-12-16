"""Zeitquelle. Tests ersetzen ``utcnow``, um Abläufe (Sperren, Timeouts) zu prüfen."""

from __future__ import annotations

from datetime import UTC, datetime


def utcnow() -> datetime:
    return datetime.now(UTC)
