"""Dokumentation je Asset, Dienstverzeichnis und Zugangsreferenzen (ohne Passwörter)."""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from nexora.db.base import Base


def _now(update: bool = False) -> Mapped[datetime]:
    if update:
        return mapped_column(
            DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
        )
    return mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


class AssetDoc(Base):
    """Freitext-Dokumentation (Markdown) eines Assets."""

    __tablename__ = "asset_doc"

    asset_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("asset.id", ondelete="CASCADE"), primary_key=True
    )
    content: Mapped[str] = mapped_column(Text, nullable=False)
    updated_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("app_user.id", ondelete="SET NULL")
    )
    updated_at: Mapped[datetime] = _now(update=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False, server_default="1")


class Service(Base):
    """Ein Dienst, der auf einem Asset läuft (z. B. Web-Oberfläche, Datenbank)."""

    __tablename__ = "service"
    __table_args__ = (
        UniqueConstraint("asset_id", "name", name="uq_service_asset_name"),
        CheckConstraint("port IS NULL OR port BETWEEN 1 AND 65535", name="port_range"),
        CheckConstraint(
            "protocol IS NULL OR protocol IN ('tcp', 'udp', 'http', 'https')",
            name="protocol_values",
        ),
        Index("ix_service_asset_id", "asset_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid()
    )
    asset_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("asset.id", ondelete="CASCADE"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    url: Mapped[str | None] = mapped_column(String(500))
    port: Mapped[int | None] = mapped_column(Integer)
    protocol: Mapped[str | None] = mapped_column(String(10))
    description: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = _now()
    updated_at: Mapped[datetime] = _now(update=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False, server_default="1")


ACCESS_CATEGORIES = ("admin", "service", "device", "web", "provider", "other")


class AccessRef(Base):
    """Zugang zu einem Asset: Benutzer, Adresse, Ablageort und optional ein verschlüsseltes
    Passwort, das nur Benutzer mit dem Recht „Passwörter abrufen“ kopieren können."""

    __tablename__ = "access_ref"
    __table_args__ = (
        Index("ix_access_ref_asset_id", "asset_id"),
        CheckConstraint(
            "category IN (" + ", ".join(f"'{c}'" for c in ACCESS_CATEGORIES) + ")",
            name="category_values",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid()
    )
    asset_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("asset.id", ondelete="CASCADE")
    )
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    # Administrator, Dienstkonto, Gerät, Webportal, Anbieter, Sonstiges
    category: Mapped[str] = mapped_column(String(20), nullable=False, server_default="other")
    username: Mapped[str | None] = mapped_column(String(200))
    url: Mapped[str | None] = mapped_column(String(500))
    storage_location: Mapped[str | None] = mapped_column(String(200))
    notes: Mapped[str | None] = mapped_column(Text)
    # Passwort verschlüsselt im Secret-Speicher (AES-256-GCM); nie in Listen oder Berichten
    password_secret_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("secret.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = _now()
    updated_at: Mapped[datetime] = _now(update=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False, server_default="1")


class AccessSecret(Base):
    """Weiteres Geheimnis eines Zugangs (PIN, Wiederherstellungsschlüssel …), verschlüsselt
    wie das Passwort und mit denselben Regeln für den Abruf."""

    __tablename__ = "access_secret"
    __table_args__ = (
        UniqueConstraint("access_id", "label", name="uq_access_secret_label"),
        Index("ix_access_secret_access_id", "access_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid()
    )
    access_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("access_ref.id", ondelete="CASCADE"), nullable=False
    )
    label: Mapped[str] = mapped_column(String(50), nullable=False)
    secret_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("secret.id", ondelete="CASCADE"), nullable=False
    )
    created_at: Mapped[datetime] = _now()
