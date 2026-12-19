"""Speichern und Lesen verschlüsselter Geheimnisse in der Tabelle ``secret``."""

from __future__ import annotations

import uuid

from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession

from nexora.db.models import Secret
from nexora.security.secretbox import SecretBox


def _aad(secret_id: uuid.UUID, purpose: str) -> bytes:
    return f"{secret_id}|{purpose}".encode()


class SecretStore:
    def __init__(self, box: SecretBox) -> None:
        self._box = box

    def token(self, purpose: str, data: str) -> str:
        return self._box.token(purpose, data)

    async def create(self, db: AsyncSession, purpose: str, plaintext: str) -> Secret:
        secret_id = uuid.uuid4()
        nonce, ciphertext = self._box.encrypt(plaintext.encode("utf-8"), _aad(secret_id, purpose))
        secret = Secret(
            id=secret_id,
            purpose=purpose,
            nonce=nonce,
            ciphertext=ciphertext,
            key_version=self._box.key_version,
        )
        db.add(secret)
        await db.flush()
        return secret

    async def read(self, db: AsyncSession, secret_id: uuid.UUID, purpose: str) -> str:
        secret = await db.get(Secret, secret_id)
        if secret is None or secret.purpose != purpose:
            raise LookupError(f"Geheimnis {secret_id} ({purpose}) nicht gefunden")
        plaintext = self._box.decrypt(secret.nonce, secret.ciphertext, _aad(secret.id, purpose))
        return plaintext.decode("utf-8")

    async def delete(self, db: AsyncSession, secret_id: uuid.UUID) -> None:
        await db.execute(delete(Secret).where(Secret.id == secret_id))
