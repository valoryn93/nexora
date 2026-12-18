"""Standorte und frei definierbare Dokumentationsarten (Vorlagen und Einträge).

Vorbild sind die „Flexible Assets“ von IT Glue: Eine Vorlage beschreibt die Felder
(Internetzugang, WLAN, Lizenz …), Einträge füllen sie. Geheimnisfelder landen nie in
``values``, sondern verschlüsselt im Secret-Speicher (Tabelle ``doc_record_secret``).
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    Boolean,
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
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from nexora.db.base import Base


def _now(update: bool = False) -> Mapped[datetime]:
    if update:
        return mapped_column(
            DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
        )
    return mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


def _pk() -> Mapped[uuid.UUID]:
    return mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid()
    )


class Site(Base):
    """Ein Standort, z. B. „Tatern“ oder „Harlingen“."""

    __tablename__ = "site"
    __table_args__ = (UniqueConstraint("name", name="uq_site_name"),)

    id: Mapped[uuid.UUID] = _pk()
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    address: Mapped[str | None] = mapped_column(String(300))
    description: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = _now()
    updated_at: Mapped[datetime] = _now(update=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False, server_default="1")


class DocTemplate(Base):
    """Eine Dokumentationsart mit ihren Feldern (``fields`` ist eine geprüfte Liste)."""

    __tablename__ = "doc_template"
    __table_args__ = (
        UniqueConstraint("key", name="uq_doc_template_key"),
        UniqueConstraint("name", name="uq_doc_template_name"),
        CheckConstraint("key ~ '^[a-z][a-z0-9_]{1,39}$'", name="key_format"),
    )

    id: Mapped[uuid.UUID] = _pk()
    key: Mapped[str] = mapped_column(String(40), nullable=False)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    icon: Mapped[str] = mapped_column(String(30), nullable=False, server_default="doc")
    fields: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, nullable=False, server_default="[]")
    builtin: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    position: Mapped[int] = mapped_column(Integer, nullable=False, server_default="100")
    created_at: Mapped[datetime] = _now()
    updated_at: Mapped[datetime] = _now(update=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False, server_default="1")


class DocRecord(Base):
    """Ein Eintrag einer Vorlage, z. B. „Glasfaser Lünecom“ vom Typ Internetzugang."""

    __tablename__ = "doc_record"
    __table_args__ = (
        Index("ix_doc_record_template_id", "template_id"),
        Index("ix_doc_record_site_id", "site_id"),
        Index("ix_doc_record_pinned", "pinned", postgresql_where="pinned"),
    )

    id: Mapped[uuid.UUID] = _pk()
    template_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("doc_template.id", ondelete="RESTRICT"), nullable=False
    )
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    site_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("site.id", ondelete="SET NULL")
    )
    # Feldwerte ohne Geheimnisse; Schlüssel sind die Feldschlüssel der Vorlage
    values: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, server_default="{}")
    # „Wichtig“: erscheint angeheftet in der Übersicht
    pinned: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    updated_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("app_user.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = _now()
    updated_at: Mapped[datetime] = _now(update=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False, server_default="1")


class DocRecordSecret(Base):
    """Verschlüsselter Wert eines Geheimnisfelds eines Eintrags."""

    __tablename__ = "doc_record_secret"

    record_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("doc_record.id", ondelete="CASCADE"), primary_key=True
    )
    field_key: Mapped[str] = mapped_column(String(40), primary_key=True)
    secret_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("secret.id", ondelete="CASCADE"), nullable=False
    )
