"""Zufällige Tokens für Sessions, CSRF und Wiederherstellungscodes."""

from __future__ import annotations

import hashlib
import hmac
import secrets

TOKEN_BYTES = 32
_RECOVERY_ALPHABET = "abcdefghjkmnpqrstuvwxyz23456789"  # ohne 0/o, 1/l/i


def new_token() -> str:
    return secrets.token_urlsafe(TOKEN_BYTES)


def hash_token(token: str) -> bytes:
    """SHA-256 genügt hier: Tokens haben 256 Bit Zufall und sind nicht erratbar."""
    return hashlib.sha256(token.encode("utf-8")).digest()


def tokens_equal(a: str, b: str) -> bool:
    return hmac.compare_digest(a.encode("utf-8"), b.encode("utf-8"))


def new_recovery_code() -> str:
    """Code im Format xxxx-xxxx-xxxx (ca. 59 Bit Zufall)."""
    chars = "".join(secrets.choice(_RECOVERY_ALPHABET) for _ in range(12))
    return f"{chars[0:4]}-{chars[4:8]}-{chars[8:12]}"


def normalize_recovery_code(code: str) -> str:
    return "".join(ch for ch in code.casefold() if ch.isalnum())


def hash_recovery_code(code: str) -> bytes:
    return hashlib.sha256(normalize_recovery_code(code).encode("ascii", "ignore")).digest()
