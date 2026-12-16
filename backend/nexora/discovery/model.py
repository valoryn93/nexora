"""Neutrale Beschreibung dessen, was eine Quelle gefunden hat."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class ObservedInterface(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(max_length=64)
    mac: str | None = None
    bridge: str | None = Field(default=None, max_length=64)
    vlan_ids: list[int] = Field(default_factory=list)
    mtu: int | None = None
    description: str | None = Field(default=None, max_length=200)
    # Adressen mit Präfixlänge, z. B. "192.168.10.20/24"
    addresses: list[str] = Field(default_factory=list)


class Observation(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # Stabiler Schlüssel, z. B. "pve:pve1:lxc:101" (wird als Identität gespeichert)
    external_key: str = Field(max_length=253)
    asset_type: str
    name: str = Field(max_length=100)
    hostname: str | None = Field(default=None, max_length=253)
    # Schlüssel des übergeordneten Assets (z. B. des Proxmox-Knotens)
    parent_key: str | None = None
    interfaces: list[ObservedInterface] = Field(default_factory=list)
    facts: dict[str, Any] = Field(default_factory=dict)
    # Adressen, über die ein vorhandenes Asset als Vorschlag gefunden werden kann
    match_addresses: list[str] = Field(default_factory=list)


class BackupState(BaseModel):
    """Sicherungsstand eines Gasts laut PBS."""

    model_config = ConfigDict(extra="forbid")

    count: int = 0
    last_at: str | None = None
    verify: str = "none"  # ok, failed, none
    protected: bool = False
    size_bytes: int | None = None
    datastore: str | None = None
    namespace: str | None = None
    locations: list[str] = Field(default_factory=list)


class ObservedNetwork(BaseModel):
    model_config = ConfigDict(extra="forbid")

    cidr: str
    name: str = Field(max_length=100)
    vlan_id: int | None = None
    gateway: str | None = None


class ObservedClient(BaseModel):
    """Gerät aus DHCP-Lease oder ARP-Tabelle."""

    model_config = ConfigDict(extra="forbid")

    mac: str
    address: str | None = None
    hostname: str | None = Field(default=None, max_length=253)
    vendor: str | None = Field(default=None, max_length=200)
    interface: str | None = Field(default=None, max_length=100)
    seen_via: str  # dhcp-static, dhcp-dynamic, arp


class CollectionResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # Alle Schlüssel dieser Quelle beginnen hiermit (für „nicht mehr gesehen“)
    scope_prefix: str
    observations: list[Observation] = Field(default_factory=list)
    # False, wenn Teile nicht gelesen werden konnten: dann wird nichts als fehlend markiert
    complete: bool = True
    warnings: list[str] = Field(default_factory=list)
    # Nur PBS: Sicherungsstand je Gast, Schlüssel "vm:101" bzw. "lxc:101"
    backups: dict[str, BackupState] | None = None
    # Nur OPNsense: Netze aus den Schnittstellen und Geräte aus DHCP/ARP
    networks: list[ObservedNetwork] | None = None
    clients: list[ObservedClient] | None = None
