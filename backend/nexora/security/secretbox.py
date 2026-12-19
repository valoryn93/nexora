"""Verschlüsselung gespeicherter Geheimnisse (AES-256-GCM).

Der Master-Schlüssel liegt als Datei außerhalb der Datenbank. Aus ihm wird per
HKDF-SHA256 der eigentliche Datenschlüssel abgeleitet. Jedes Geheimnis hat ein
eigenes 96-Bit-Nonce; die Secret-ID und der Verwendungszweck sind als
Associated Data gebunden, damit Chiffrate nicht zwischen Datensätzen
vertauscht werden können.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import os
import stat
from pathlib import Path

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

KEY_BYTES = 32
NONCE_BYTES = 12
CURRENT_KEY_VERSION = 1
_HKDF_INFO = b"nexora/secrets/v1"
_TOKEN_INFO = b"nexora/tokens/v1"


class MasterKeyError(Exception):
    """Der Master-Schlüssel fehlt, ist ungültig oder zu offen lesbar."""


class DecryptionError(Exception):
    """Ein Geheimnis lässt sich nicht entschlüsseln (falscher Schlüssel oder Manipulation)."""


def generate_master_key() -> str:
    return base64.b64encode(os.urandom(KEY_BYTES)).decode("ascii")


def load_master_key(path: Path, *, enforce_permissions: bool = True) -> bytes:
    try:
        info = path.stat()
    except FileNotFoundError:
        raise MasterKeyError(f"Master-Schlüssel nicht gefunden: {path}") from None
    except PermissionError:
        raise MasterKeyError(f"Keine Leseberechtigung für den Master-Schlüssel: {path}") from None
    if enforce_permissions:
        mode = stat.S_IMODE(info.st_mode)
        # Erlaubt: Lesen für Eigentümer und Gruppe. Verboten: Schreiben für die Gruppe,
        # jeder Zugriff für andere.
        if mode & 0o027:
            raise MasterKeyError(
                f"Master-Schlüssel {path} hat zu offene Rechte ({mode:o}); "
                "erlaubt sind höchstens 0440"
            )
    try:
        raw = base64.b64decode(path.read_text("ascii").strip(), validate=True)
    except (binascii.Error, UnicodeDecodeError, ValueError):
        raise MasterKeyError(f"Master-Schlüssel {path} ist kein gültiges Base64") from None
    except PermissionError:
        raise MasterKeyError(f"Keine Leseberechtigung für den Master-Schlüssel: {path}") from None
    if len(raw) != KEY_BYTES:
        raise MasterKeyError(f"Master-Schlüssel {path} muss {KEY_BYTES} Bytes lang sein")
    return raw


class SecretBox:
    def __init__(self, master_key: bytes) -> None:
        if len(master_key) != KEY_BYTES:
            raise MasterKeyError(f"Master-Schlüssel muss {KEY_BYTES} Bytes lang sein")
        data_key = HKDF(
            algorithm=hashes.SHA256(), length=KEY_BYTES, salt=None, info=_HKDF_INFO
        ).derive(master_key)
        self._aead = AESGCM(data_key)
        # Eigener Schlüssel für Zugriffs-Token, unabhängig vom Datenschlüssel.
        self._token_key = HKDF(
            algorithm=hashes.SHA256(), length=KEY_BYTES, salt=None, info=_TOKEN_INFO
        ).derive(master_key)
        self.key_version = CURRENT_KEY_VERSION

    def token(self, purpose: str, data: str) -> str:
        """Zustandsloses Token (HMAC-SHA256, hex) für einen Zweck und feste Eingabedaten."""
        message = purpose.encode() + b"\0" + data.encode()
        return hmac.new(self._token_key, message, hashlib.sha256).hexdigest()

    def encrypt(self, plaintext: bytes, associated_data: bytes) -> tuple[bytes, bytes]:
        nonce = os.urandom(NONCE_BYTES)
        return nonce, self._aead.encrypt(nonce, plaintext, associated_data)

    def decrypt(self, nonce: bytes, ciphertext: bytes, associated_data: bytes) -> bytes:
        try:
            return self._aead.decrypt(nonce, ciphertext, associated_data)
        except InvalidTag:
            raise DecryptionError("Geheimnis konnte nicht entschlüsselt werden") from None
