"""Netzwerkgeräte (SNMP), Verbindungen zwischen Schnittstellen und Netzwerk-Clients."""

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
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import ARRAY, INET, MACADDR, UUID
from sqlalchemy.orm import Mapped, mapped_column

from nexora.db.base import Base


def _uuid_pk() -> Mapped[uuid.UUID]:
    return mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid()
    )


class SnmpProfile(Base):
    """Zugangsdaten für SNMP (v2c-Community oder v3-Benutzer), mehrfach verwendbar."""

    __tablename__ = "snmp_profile"
    __table_args__ = (
        UniqueConstraint("name", name="uq_snmp_profile_name"),
        CheckConstraint("snmp_version IN ('1', '2c', '3')", name="version_values"),
        CheckConstraint(
            "auth_protocol IS NULL OR auth_protocol IN ('SHA', 'SHA-256', 'SHA-512', 'MD5')",
            name="auth_values",
        ),
        CheckConstraint(
            "priv_protocol IS NULL OR priv_protocol IN ('AES', 'AES-256', 'DES')",
            name="priv_values",
        ),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    snmp_version: Mapped[str] = mapped_column(String(2), nullable=False)
    username: Mapped[str | None] = mapped_column(String(64))
    auth_protocol: Mapped[str | None] = mapped_column(String(10))
    priv_protocol: Mapped[str | None] = mapped_column(String(10))
    # JSON mit community bzw. auth_key/priv_key, verschlüsselt
    secret_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("secret.id", ondelete="RESTRICT"), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False, server_default="1")


class SnmpTarget(Base):
    __tablename__ = "snmp_target"
    __table_args__ = (
        CheckConstraint("port BETWEEN 1 AND 65535", name="port_range"),
        CheckConstraint(
            "last_status IS NULL OR last_status IN ('succeeded','partial','failed')",
            name="status_values",
        ),
    )

    asset_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("asset.id", ondelete="CASCADE"), primary_key=True
    )
    profile_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("snmp_profile.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="true")
    address: Mapped[str | None] = mapped_column(INET)
    port: Mapped[int] = mapped_column(Integer, nullable=False, server_default="161")
    read_fdb: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="true")
    last_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_status: Mapped[str | None] = mapped_column(String(20))
    last_message: Mapped[str | None] = mapped_column(Text)
    version: Mapped[int] = mapped_column(Integer, nullable=False, server_default="1")


class InterfaceLink(Base):
    """Was an einer Schnittstelle hängt: LLDP-Nachbar oder per MAC-Tabelle gelerntes Gerät."""

    __tablename__ = "interface_link"
    __table_args__ = (
        UniqueConstraint("interface_id", "kind", "remote_key", name="uq_interface_link"),
        CheckConstraint("kind IN ('lldp', 'fdb')", name="kind_values"),
        Index("ix_interface_link_remote_asset_id", "remote_asset_id"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    interface_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("interface.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    kind: Mapped[str] = mapped_column(String(10), nullable=False)
    # LLDP: Chassis-ID|Port-ID, MAC-Tabelle: MAC-Adresse
    remote_key: Mapped[str] = mapped_column(String(300), nullable=False)
    remote_asset_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("asset.id", ondelete="SET NULL")
    )
    remote_interface_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("interface.id", ondelete="SET NULL")
    )
    remote_name: Mapped[str | None] = mapped_column(String(255))
    remote_port: Mapped[str | None] = mapped_column(String(255))
    remote_description: Mapped[str | None] = mapped_column(String(500))
    remote_mac: Mapped[str | None] = mapped_column(MACADDR)
    remote_address: Mapped[str | None] = mapped_column(INET)
    vlan_id: Mapped[int | None] = mapped_column(Integer)
    # Port mit vielen Geräten oder LLDP-Nachbar: vermutlich Verbindung zu einem Switch
    uplink: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    last_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class NetworkClient(Base):
    """Gerät aus DHCP-Leases oder ARP-Tabelle (OPNsense), das noch kein Asset sein muss."""

    __tablename__ = "network_client"
    __table_args__ = (
        UniqueConstraint("mac", name="uq_network_client_mac"),
        Index("ix_network_client_last_seen", "last_seen_at"),
        Index("ix_network_client_address", "address"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    # Bei Scan-Treffern außerhalb des eigenen Netzsegments ist die MAC unbekannt
    mac: Mapped[str | None] = mapped_column(MACADDR)
    address: Mapped[str | None] = mapped_column(INET)
    hostname: Mapped[str | None] = mapped_column(String(253))
    vendor: Mapped[str | None] = mapped_column(String(200))
    interface: Mapped[str | None] = mapped_column(String(100))
    # Offene TCP-Ports aus dem Netzwerkscan
    open_ports: Mapped[list[int]] = mapped_column(
        ARRAY(Integer), nullable=False, server_default="{}"
    )
    # dhcp-static, dhcp-dynamic, arp, scan
    seen_via: Mapped[str] = mapped_column(String(20), nullable=False)
    source_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("discovery_source.id", ondelete="SET NULL")
    )
    asset_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("asset.id", ondelete="SET NULL"), index=True
    )
    ignored: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    first_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    last_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
