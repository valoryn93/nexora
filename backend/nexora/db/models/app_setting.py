"""Systemweite Schlüssel-Wert-Einstellungen (z. B. Installations-ID)."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import CheckConstraint, DateTime, String, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from nexora.db.base import Base

INSTALLATION_ID_KEY = "installation_id"


class AppSetting(Base):
    __tablename__ = "app_setting"
    __table_args__ = (CheckConstraint("key ~ '^[a-z][a-z0-9_.]{1,99}$'", name="key_format"),)

    key: Mapped[str] = mapped_column(String(100), primary_key=True)
    value: Mapped[Any] = mapped_column(JSONB, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )
