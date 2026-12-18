"""Bestand: Assets, Identitäten, Fakten, Schnittstellen, IP-Adressen, Netze, Historie."""

from __future__ import annotations

import enum
import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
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
from sqlalchemy.dialects.postgresql import ARRAY, CIDR, INET, JSONB, MACADDR, UUID
from sqlalchemy.orm import Mapped, mapped_column

from nexora.db.base import Base


def _enum(cls: type[enum.Enum], name: str) -> Enum:
    return Enum(cls, name=name, values_callable=lambda e: [m.value for m in e])


class AssetType(enum.StrEnum):
    PVE_NODE = "pve_node"
    LXC = "lxc"
    VM = "vm"
    PBS = "pbs"
    SERVER = "server"
    NAS = "nas"
    ROUTER = "router"
    FIREWALL = "firewall"
    SWITCH = "switch"
    ACCESS_POINT = "access_point"
    HOME_ASSISTANT = "home_assistant"
    CLIENT = "client"
    PRINTER = "printer"
    IOT = "iot"
    UPS = "ups"
    OTHER = "other"


class AssetStatus(enum.StrEnum):
    ACTIVE = "active"
    INACTIVE = "inactive"
    MISSING = "missing"  # von der Discovery länger nicht gesehen
    RETIRED = "retired"


class RecordSource(enum.StrEnum):
    MANUAL = "manual"
    DISCOVERY = "discovery"


class IdentityKind(enum.StrEnum):
    MAC = "mac"
    SERIAL = "serial"
    HOSTNAME = "hostname"
    MACHINE_ID = "machine_id"
    VMID = "vmid"
    # Stabiler Schlüssel einer Discovery-Quelle, z. B. "pve:pve1:lxc:101"
    EXTERNAL = "external"


def _created() -> Mapped[datetime]:
    return mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


def _updated() -> Mapped[datetime]:
    return mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )


def _uuid_pk() -> Mapped[uuid.UUID]:
    return mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid()
    )


NETWORK_KINDS = ("management", "server", "clients", "iot", "dmz", "guest", "vpn", "wan", "other")


class Network(Base):
    __tablename__ = "network"
    __table_args__ = (
        CheckConstraint("vlan_id IS NULL OR vlan_id BETWEEN 1 AND 4094", name="vlan_range"),
        CheckConstraint(
            "kind IS NULL OR kind IN (" + ", ".join(f"'{k}'" for k in NETWORK_KINDS) + ")",
            name="kind_values",
        ),
        UniqueConstraint("cidr", name="uq_network_cidr"),
        Index("ix_network_site_id", "site_id"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    vlan_id: Mapped[int | None] = mapped_column(Integer)
    cidr: Mapped[str] = mapped_column(CIDR, nullable=False)
    gateway: Mapped[str | None] = mapped_column(INET)
    dns_servers: Mapped[list[str]] = mapped_column(ARRAY(INET), nullable=False, server_default="{}")
    purpose: Mapped[str | None] = mapped_column(String(200))
    description: Mapped[str | None] = mapped_column(Text)
    site_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("site.id", ondelete="SET NULL")
    )
    # Art des Netzes (Management, Server, Clients, IoT, DMZ, Gast, VPN, WAN, Sonstiges)
    kind: Mapped[str | None] = mapped_column(String(20))
    dns_suffix: Mapped[str | None] = mapped_column(String(253))
    # DHCP-Bereich als „erste-letzte“ Adresse, z. B. 192.168.20.10-192.168.20.199
    dhcp_range: Mapped[str | None] = mapped_column(String(100))
    ipv6_prefix: Mapped[str | None] = mapped_column(CIDR)
    source: Mapped[RecordSource] = mapped_column(
        _enum(RecordSource, "record_source"), nullable=False, server_default="manual"
    )
    # Von Hand geänderte Felder; die Discovery überschreibt sie nie.
    locked_fields: Mapped[list[str]] = mapped_column(
        ARRAY(String(50)), nullable=False, server_default="{}"
    )
    created_at: Mapped[datetime] = _created()
    updated_at: Mapped[datetime] = _updated()
    version: Mapped[int] = mapped_column(Integer, nullable=False, server_default="1")


class Asset(Base):
    __tablename__ = "asset"
    __table_args__ = (
        CheckConstraint("parent_id IS NULL OR parent_id <> id", name="not_own_parent"),
        CheckConstraint(
            "connected_to_id IS NULL OR connected_to_id <> id", name="not_own_connection"
        ),
        Index("ix_asset_name", "name"),
        Index("ix_asset_parent_id", "parent_id"),
        Index("ix_asset_connected_to_id", "connected_to_id"),
        Index("ix_asset_site_id", "site_id"),
        Index("ix_asset_tags", "tags", postgresql_using="gin"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    asset_type: Mapped[AssetType] = mapped_column(_enum(AssetType, "asset_type"), nullable=False)
    status: Mapped[AssetStatus] = mapped_column(
        _enum(AssetStatus, "asset_status"), nullable=False, server_default="active"
    )
    # „Läuft auf“: Host, auf dem das System läuft (z. B. LXC auf einem Proxmox-Knoten)
    parent_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("asset.id", ondelete="SET NULL")
    )
    # „Verbunden mit“: Gerät, hinter dem das System im Netz hängt (Firewall, Switch …)
    connected_to_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("asset.id", ondelete="SET NULL")
    )
    hostname: Mapped[str | None] = mapped_column(String(253))
    description: Mapped[str | None] = mapped_column(Text)
    # „Funktion“: wofür das Gerät da ist, z. B. „PiHole Gastnetz“
    role: Mapped[str | None] = mapped_column(String(200))
    site_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("site.id", ondelete="SET NULL")
    )
    # Ort innerhalb des Standorts, z. B. „Keller, Rack“
    location: Mapped[str | None] = mapped_column(String(200))
    manufacturer: Mapped[str | None] = mapped_column(String(100))
    model: Mapped[str | None] = mapped_column(String(100))
    serial_number: Mapped[str | None] = mapped_column(String(100))
    tags: Mapped[list[str]] = mapped_column(ARRAY(String(50)), nullable=False, server_default="{}")
    source: Mapped[RecordSource] = mapped_column(
        _enum(RecordSource, "record_source"), nullable=False, server_default="manual"
    )
    # Von Hand gesetzte Felder; die Discovery überschreibt sie nie.
    locked_fields: Mapped[list[str]] = mapped_column(
        ARRAY(String(50)), nullable=False, server_default="{}"
    )
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = _created()
    updated_at: Mapped[datetime] = _updated()
    version: Mapped[int] = mapped_column(Integer, nullable=False, server_default="1")


class AssetIdentity(Base):
    """Merkmale, an denen die Discovery ein Asset wiedererkennt."""

    __tablename__ = "asset_identity"
    __table_args__ = (UniqueConstraint("kind", "value", name="uq_asset_identity_kind_value"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    asset_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("asset.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    kind: Mapped[IdentityKind] = mapped_column(_enum(IdentityKind, "identity_kind"), nullable=False)
    value: Mapped[str] = mapped_column(String(253), nullable=False)
    source: Mapped[RecordSource] = mapped_column(
        _enum(RecordSource, "record_source"), nullable=False
    )


class AssetFact(Base):
    """Erweiterbare Eigenschaften (Betriebssystem, CPU, RAM …) mit Herkunft."""

    __tablename__ = "asset_fact"
    __table_args__ = (
        UniqueConstraint("asset_id", "key", name="uq_asset_fact_asset_id_key"),
        CheckConstraint("key ~ '^[a-z][a-z0-9_.]{0,63}$'", name="key_format"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    asset_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("asset.id", ondelete="CASCADE"), nullable=False
    )
    key: Mapped[str] = mapped_column(String(64), nullable=False)
    value: Mapped[Any] = mapped_column(JSONB, nullable=False)
    source: Mapped[RecordSource] = mapped_column(
        _enum(RecordSource, "record_source"), nullable=False
    )
    collected_at: Mapped[datetime] = _created()


class Interface(Base):
    __tablename__ = "interface"
    __table_args__ = (
        UniqueConstraint("asset_id", "name", name="uq_interface_asset_id_name"),
        CheckConstraint("mtu IS NULL OR mtu BETWEEN 68 AND 65535", name="mtu_range"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    asset_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("asset.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    name: Mapped[str] = mapped_column(String(64), nullable=False)
    mac: Mapped[str | None] = mapped_column(MACADDR)
    mtu: Mapped[int | None] = mapped_column(Integer)
    vlan_ids: Mapped[list[int]] = mapped_column(ARRAY(Integer), nullable=False, server_default="{}")
    bridge: Mapped[str | None] = mapped_column(String(64))
    description: Mapped[str | None] = mapped_column(String(200))
    source: Mapped[RecordSource] = mapped_column(
        _enum(RecordSource, "record_source"), nullable=False, server_default="manual"
    )
    created_at: Mapped[datetime] = _created()


class IpAddress(Base):
    __tablename__ = "ip_address"
    __table_args__ = (
        UniqueConstraint("interface_id", "address", name="uq_ip_address_interface_id_address"),
        Index("ix_ip_address_address", "address"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    interface_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("interface.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    # Adresse mit Präfixlänge (z. B. 192.168.10.20/24)
    address: Mapped[str] = mapped_column(INET, nullable=False)
    network_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("network.id", ondelete="SET NULL"), index=True
    )
    is_primary: Mapped[bool] = mapped_column(nullable=False, server_default="false")
    source: Mapped[RecordSource] = mapped_column(
        _enum(RecordSource, "record_source"), nullable=False, server_default="manual"
    )
    created_at: Mapped[datetime] = _created()


class ChangeEvent(Base):
    """Bestandshistorie. Nur anhängen: UPDATE und DELETE verhindert ein Trigger."""

    __tablename__ = "change_event"
    __table_args__ = (
        Index("ix_change_event_object", "object_type", "object_id"),
        Index("ix_change_event_asset_id", "asset_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    occurred_at: Mapped[datetime] = _created()
    object_type: Mapped[str] = mapped_column(String(30), nullable=False)
    object_id: Mapped[str] = mapped_column(String(100), nullable=False)
    # Zuordnung zum Asset (auch bei Schnittstellen und Adressen), ohne Fremdschlüssel,
    # damit die Historie das Löschen eines Assets überdauert.
    asset_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    action: Mapped[str] = mapped_column(String(20), nullable=False)
    changes: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, server_default="{}")
    source: Mapped[RecordSource] = mapped_column(
        _enum(RecordSource, "record_source"), nullable=False
    )
    user_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    username: Mapped[str | None] = mapped_column(String(63))
