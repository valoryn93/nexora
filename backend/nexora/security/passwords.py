"""Passwort-Hashing (Argon2id) und Passwortregeln (NIST SP 800-63B)."""

from __future__ import annotations

import contextlib
import unicodedata
from functools import lru_cache
from importlib.resources import files

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

MIN_LENGTH = 12
MAX_LENGTH = 128

# Parameter über dem OWASP-Minimum (Argon2id, 64 MiB, 3 Durchläufe, 4 Threads).
_hasher = PasswordHasher(time_cost=3, memory_cost=65_536, parallelism=4)

# Wird bei unbekanntem Benutzernamen geprüft, damit die Antwortzeit nicht verrät,
# ob ein Konto existiert.
_DUMMY_HASH = _hasher.hash("nexora-dummy-passwort-fuer-gleiche-laufzeit")


class PasswordPolicyError(ValueError):
    """Das Passwort erfüllt die Regeln nicht. Die Meldung ist für Benutzer bestimmt."""


def _normalize(password: str) -> str:
    # NFKC, damit optisch gleiche Eingaben auf allen Geräten gleich gehasht werden.
    return unicodedata.normalize("NFKC", password)


def hash_password(password: str) -> str:
    return _hasher.hash(_normalize(password))


def verify_password(password_hash: str | None, password: str) -> tuple[bool, bool]:
    """Prüft ein Passwort. Rückgabe: (korrekt, Hash sollte erneuert werden).

    Bei ``password_hash is None`` (unbekanntes Konto) wird trotzdem ein Hash geprüft.
    """
    candidate = _normalize(password)
    if password_hash is None:
        with contextlib.suppress(VerificationError):
            _hasher.verify(_DUMMY_HASH, candidate)
        return False, False
    try:
        _hasher.verify(password_hash, candidate)
    except VerifyMismatchError:
        return False, False
    except (VerificationError, InvalidHashError):
        return False, False
    return True, _hasher.check_needs_rehash(password_hash)


@lru_cache(maxsize=1)
def _common_passwords() -> frozenset[str]:
    text = files("nexora.security").joinpath("common_passwords.txt").read_text("utf-8")
    return frozenset(
        line.strip().casefold() for line in text.splitlines() if line.strip() and line[0] != "#"
    )


def validate_password(password: str, username: str | None = None) -> None:
    """Wirft :class:`PasswordPolicyError`, wenn das Passwort nicht zulässig ist."""
    normalized = _normalize(password)
    if len(normalized) < MIN_LENGTH:
        raise PasswordPolicyError(f"Das Passwort muss mindestens {MIN_LENGTH} Zeichen lang sein.")
    if len(normalized) > MAX_LENGTH:
        raise PasswordPolicyError(f"Das Passwort darf höchstens {MAX_LENGTH} Zeichen lang sein.")
    if not normalized.strip():
        raise PasswordPolicyError("Das Passwort darf nicht nur aus Leerzeichen bestehen.")
    folded = normalized.casefold()
    if folded in _common_passwords():
        raise PasswordPolicyError("Dieses Passwort ist zu verbreitet. Bitte ein anderes wählen.")
    if len(set(folded)) <= 3:
        raise PasswordPolicyError("Das Passwort besteht aus zu wenigen verschiedenen Zeichen.")
    if username and len(username) >= 3 and username.casefold() in folded:
        raise PasswordPolicyError("Das Passwort darf den Benutzernamen nicht enthalten.")
