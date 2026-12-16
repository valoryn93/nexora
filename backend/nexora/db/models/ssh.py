"""SSH-Discovery: Schlüssel von Nexora, Ziele mit Hostkeys, Paketbestand."""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    SmallInteger,
    String,
    Text,
    func,
)
from sqlalchemy.dialects.postgresql import INET, UUID
from sqlalchemy.orm import Mapped, mapped_column

from nexora.db.base import Base

SSH_STATUSES = ("succeeded", "partial", "failed", "hostkey")


class SshIdentity(Base):
    """Das eine Schlüsselpaar, mit dem sich Nexora als nexora-ro anmeldet."""

    __tablename__ = "ssh_identity"
    __table_args__ = (CheckConstraint("id = 1", name="single_row"),)

    id: Mapped[int] = mapped_column(SmallInteger, primary_key=True, default=1)
    public_key: Mapped[str] = mapped_column(Text, nullable=False)
    fingerprint: Mapped[str] = mapped_column(String(100), nullable=False)
    secret_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("secret.id", ondelete="RESTRICT"), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class SshTarget(Base):
    __tablename__ = "ssh_target"
    __table_args__ = (
        CheckConstraint("port BETWEEN 1 AND 65535", name="port_range"),
        CheckConstraint("username ~ '^[a-z_][a-z0-9_-]{0,31}$'", name="username_format"),
        CheckConstraint(
            "last_status IS NULL OR last_status IN ('succeeded','partial','failed','hostkey')",
            name="status_values",
        ),
    )

    asset_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("asset.id", ondelete="CASCADE"), primary_key=True
    )
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="true")
    # Leer = primäre IP-Adresse des Assets
    address: Mapped[str | None] = mapped_column(INET)
    port: Mapped[int] = mapped_column(Integer, nullable=False, server_default="22")
    username: Mapped[str] = mapped_column(String(32), nullable=False, server_default="nexora-ro")
    host_key: Mapped[str | None] = mapped_column(Text)
    host_key_fingerprint: Mapped[str | None] = mapped_column(String(100))
    pending_host_key: Mapped[str | None] = mapped_column(Text)
    pending_fingerprint: Mapped[str | None] = mapped_column(String(100))
    last_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_status: Mapped[str | None] = mapped_column(String(20))
    last_message: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False, server_default="1")


class AssetPackage(Base):
    """Installierte Debian-Pakete eines Assets (aus dpkg) mit verfügbaren Updates."""

    __tablename__ = "asset_package"
    __table_args__ = (Index("ix_asset_package_name", "name"),)

    asset_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("asset.id", ondelete="CASCADE"), primary_key=True
    )
    name: Mapped[str] = mapped_column(String(128), primary_key=True)
    arch: Mapped[str] = mapped_column(String(32), primary_key=True)
    version: Mapped[str] = mapped_column(String(128), nullable=False)
    upgradable_to: Mapped[str | None] = mapped_column(String(128))
    upgrade_origin: Mapped[str | None] = mapped_column(String(128))
