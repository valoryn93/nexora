"""Discovery: Quellen (Proxmox VE, PBS) und die Freigabeliste neuer Funde."""

from __future__ import annotations

import enum
import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    Enum,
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


def _enum(cls: type[enum.Enum], name: str) -> Enum:
    return Enum(cls, name=name, values_callable=lambda e: [m.value for m in e])


class SourceKind(enum.StrEnum):
    PVE = "pve"
    PBS = "pbs"
    OPNSENSE = "opnsense"
    HOMEASSISTANT = "homeassistant"


class TlsMode(enum.StrEnum):
    # Zertifikat über seinen SHA-256-Fingerabdruck festgelegt (selbstsignierte Zertifikate)
    PINNED = "pinned"
    # Prüfung gegen die System-CAs inklusive Hostname (z. B. ACME-Zertifikate)
    SYSTEM_CA = "system_ca"
    # Unverschlüsseltes HTTP (nur Home Assistant im lokalen Netz)
    NONE = "none"


class RunStatus(enum.StrEnum):
    SUCCEEDED = "succeeded"
    PARTIAL = "partial"
    FAILED = "failed"


class CandidateStatus(enum.StrEnum):
    PENDING = "pending"
    IGNORED = "ignored"


class DiscoverySource(Base):
    __tablename__ = "discovery_source"
    __table_args__ = (
        UniqueConstraint("name", name="uq_discovery_source_name"),
        CheckConstraint(
            "interval_minutes = 0 OR interval_minutes BETWEEN 5 AND 10080",
            name="interval_range",
        ),
        CheckConstraint(
            "tls_mode <> 'pinned' OR tls_fingerprint IS NOT NULL", name="pinned_needs_fingerprint"
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid()
    )
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    kind: Mapped[SourceKind] = mapped_column(_enum(SourceKind, "source_kind"), nullable=False)
    base_url: Mapped[str] = mapped_column(String(300), nullable=False)
    token_id: Mapped[str] = mapped_column(String(200), nullable=False)
    token_secret_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("secret.id", ondelete="RESTRICT"), nullable=False
    )
    tls_mode: Mapped[TlsMode] = mapped_column(_enum(TlsMode, "tls_mode"), nullable=False)
    # SHA-256, Großbuchstaben mit Doppelpunkten (wie in der Proxmox-Oberfläche)
    tls_fingerprint: Mapped[str | None] = mapped_column(String(95))
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="true")
    # 0 = nur manuell
    interval_minutes: Mapped[int] = mapped_column(Integer, nullable=False, server_default="15")
    # Variante A: neue Funde ohne Rückfrage übernehmen
    auto_accept: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    last_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_status: Mapped[RunStatus | None] = mapped_column(_enum(RunStatus, "discovery_run_status"))
    last_message: Mapped[str | None] = mapped_column(Text)
    last_summary: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False, server_default="1")


class DiscoveryCandidate(Base):
    """Ein Fund, der noch keinem Asset zugeordnet ist (Freigabeliste)."""

    __tablename__ = "discovery_candidate"
    __table_args__ = (
        UniqueConstraint("external_key", name="uq_discovery_candidate_external_key"),
        Index("ix_discovery_candidate_status", "status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid()
    )
    source_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("discovery_source.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    external_key: Mapped[str] = mapped_column(String(253), nullable=False)
    asset_type: Mapped[str] = mapped_column(String(30), nullable=False)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    observation: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    status: Mapped[CandidateStatus] = mapped_column(
        _enum(CandidateStatus, "candidate_status"), nullable=False, server_default="pending"
    )
    # Vorschlag: vorhandenes Asset mit gleicher MAC- oder IP-Adresse
    suggested_asset_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("asset.id", ondelete="SET NULL")
    )
    suggestion_reason: Mapped[str | None] = mapped_column(String(200))
    first_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    last_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
