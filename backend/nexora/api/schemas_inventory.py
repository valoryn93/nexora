"""Schemata für Bestand (Assets, Netze, Schnittstellen) und Jobs."""

from __future__ import annotations

import re
import uuid
from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)

from nexora.api.schemas import Input
from nexora.db.models import (
    Asset,
    AssetFact,
    AssetStatus,
    AssetType,
    ChangeEvent,
    Interface,
    IpAddress,
    Job,
    JobLog,
    JobStatus,
    Network,
    RecordSource,
)

_HOSTNAME_LABEL = re.compile(r"^(?!-)[a-z0-9-]{1,63}(?<!-)$")
_MAC = re.compile(
    r"^([0-9a-f]{2}[:-]){5}[0-9a-f]{2}$|^[0-9a-f]{12}$|^([0-9a-f]{4}\.){2}[0-9a-f]{4}$"
)
_TAG = re.compile(r"^[a-z0-9][a-z0-9._-]{0,49}$")


def _blank_to_none(value: object) -> object:
    if isinstance(value, str):
        value = value.strip()
        return value or None
    return value


def _hostname(value: str | None) -> str | None:
    if value is None:
        return None
    value = value.lower().rstrip(".")
    if len(value) > 253 or not all(_HOSTNAME_LABEL.match(p) for p in value.split(".")):
        raise ValueError("ungültiger Hostname (Buchstaben, Ziffern, Bindestrich, Punkte)")
    return value


def _mac(value: str | None) -> str | None:
    if value is None:
        return None
    raw = value.lower()
    if not _MAC.match(raw):
        raise ValueError("ungültige MAC-Adresse (z. B. bc:24:11:aa:bb:cc)")
    digits = re.sub(r"[^0-9a-f]", "", raw)
    return ":".join(digits[i : i + 2] for i in range(0, 12, 2))


def _tags(value: list[str]) -> list[str]:
    cleaned = sorted({t.strip().lower() for t in value if t.strip()})
    if len(cleaned) > 20:
        raise ValueError("höchstens 20 Tags")
    for tag in cleaned:
        if not _TAG.match(tag):
            raise ValueError(f"ungültiger Tag '{tag}' (Kleinbuchstaben, Ziffern, . _ -)")
    return cleaned


# Optionale Texte: leere Eingaben werden zu None; die Länge gilt nur für echte Texte.
Str50 = Annotated[str, StringConstraints(max_length=50)]
Str64 = Annotated[str, StringConstraints(max_length=64)]
Str100 = Annotated[str, StringConstraints(max_length=100)]
Str200 = Annotated[str, StringConstraints(max_length=200)]
Str10k = Annotated[str, StringConstraints(max_length=10_000)]
Opt50 = Annotated[Str50 | None, BeforeValidator(_blank_to_none)]
Opt64 = Annotated[Str64 | None, BeforeValidator(_blank_to_none)]
Opt100 = Annotated[Str100 | None, BeforeValidator(_blank_to_none)]
OptText = Annotated[Str200 | None, BeforeValidator(_blank_to_none)]
OptLongText = Annotated[Str10k | None, BeforeValidator(_blank_to_none)]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
Hostname = Annotated[str | None, BeforeValidator(_blank_to_none), AfterValidator(_hostname)]
Mac = Annotated[str | None, BeforeValidator(_blank_to_none), AfterValidator(_mac)]
Tags = Annotated[list[str], AfterValidator(_tags)]
VlanId = Annotated[int, Field(ge=1, le=4094)]


# ---------------------------------------------------------------------- Assets


class AssetCreateIn(Input):
    name: Name
    asset_type: AssetType
    status: AssetStatus = AssetStatus.ACTIVE
    parent_id: uuid.UUID | None = None
    connected_to_id: uuid.UUID | None = None
    hostname: Hostname = None
    description: OptLongText = None
    role: OptText = None
    site_id: uuid.UUID | None = None
    location: OptText = None
    manufacturer: Opt100 = None
    model: Opt100 = None
    serial_number: Opt100 = None
    tags: Tags = Field(default_factory=list)


class AssetUpdateIn(Input):
    """Teiländerung: nur übermittelte Felder werden geändert; ``null`` leert ein Feld."""

    name: Name | None = None
    asset_type: AssetType | None = None
    status: AssetStatus | None = None
    parent_id: uuid.UUID | None = None
    connected_to_id: uuid.UUID | None = None
    hostname: Hostname = None
    description: OptLongText = None
    role: OptText = None
    site_id: uuid.UUID | None = None
    location: OptText = None
    manufacturer: Opt100 = None
    model: Opt100 = None
    serial_number: Opt100 = None
    tags: Tags | None = None

    @field_validator("name", "asset_type", "status", "tags")
    @classmethod
    def _required_not_null(cls, value: Any) -> Any:
        if value is None:
            raise ValueError("darf nicht leer sein")
        return value


class AssetBulkChanges(Input):
    """Felder, die sich für mehrere Assets gemeinsam setzen lassen; ``null`` leert das Feld."""

    parent_id: uuid.UUID | None = None
    connected_to_id: uuid.UUID | None = None
    site_id: uuid.UUID | None = None
    role: OptText = None


class AssetBulkIn(Input):
    ids: list[uuid.UUID] = Field(min_length=1, max_length=200)
    changes: AssetBulkChanges

    @field_validator("ids")
    @classmethod
    def _unique_ids(cls, value: list[uuid.UUID]) -> list[uuid.UUID]:
        if len(set(value)) != len(value):
            raise ValueError("enthält doppelte Einträge")
        return value

    @model_validator(mode="after")
    def _something_to_change(self) -> AssetBulkIn:
        if not self.changes.model_fields_set:
            raise ValueError("changes: mindestens ein Feld angeben")
        return self


class BulkOut(BaseModel):
    updated: int
    unchanged: int


class AssetOut(BaseModel):
    id: uuid.UUID
    name: str
    asset_type: AssetType
    status: AssetStatus
    parent_id: uuid.UUID | None
    connected_to_id: uuid.UUID | None
    hostname: str | None
    description: str | None
    role: str | None
    site_id: uuid.UUID | None
    location: str | None
    manufacturer: str | None
    model: str | None
    serial_number: str | None
    tags: list[str]
    source: RecordSource
    locked_fields: list[str]
    last_seen_at: datetime | None
    created_at: datetime
    updated_at: datetime
    version: int

    @classmethod
    def of(cls, asset: Asset) -> AssetOut:
        return cls.model_validate(asset, from_attributes=True)


class AssetListItem(AssetOut):
    """Eintrag der Assetliste mit Zusatzangaben für die Tabelle."""

    primary_address: str | None = None
    os: str | None = None
    parent_name: str | None = None
    connected_to_name: str | None = None
    site_name: str | None = None
    health: str = "unknown"


class AssetPage(BaseModel):
    items: list[AssetListItem]
    next_cursor: str | None


class AssetRef(BaseModel):
    id: uuid.UUID
    name: str
    asset_type: AssetType


class InterfaceOut(BaseModel):
    id: uuid.UUID
    name: str
    mac: str | None
    mtu: int | None
    vlan_ids: list[int]
    bridge: str | None
    description: str | None
    source: RecordSource

    @classmethod
    def of(cls, i: Interface) -> InterfaceOut:
        return cls(
            id=i.id,
            name=i.name,
            mac=str(i.mac) if i.mac else None,
            mtu=i.mtu,
            vlan_ids=list(i.vlan_ids),
            bridge=i.bridge,
            description=i.description,
            source=i.source,
        )


class AddressOut(BaseModel):
    id: uuid.UUID
    interface_id: uuid.UUID
    address: str
    network_id: uuid.UUID | None
    is_primary: bool
    source: RecordSource
    conflicts: list[str] = []

    @classmethod
    def of(cls, a: IpAddress, conflicts: list[str] | None = None) -> AddressOut:
        return cls(
            id=a.id,
            interface_id=a.interface_id,
            address=str(a.address),
            network_id=a.network_id,
            is_primary=a.is_primary,
            source=a.source,
            conflicts=conflicts or [],
        )


class FactOut(BaseModel):
    key: str
    value: Any
    source: RecordSource
    collected_at: datetime

    @classmethod
    def of(cls, f: AssetFact) -> FactOut:
        return cls(key=f.key, value=f.value, source=f.source, collected_at=f.collected_at)


class NetworkRef(BaseModel):
    id: uuid.UUID
    name: str
    cidr: str


class NetworkSummaryOut(BaseModel):
    primary_address: str | None
    interface: str | None
    network: NetworkRef | None
    subnet: str | None
    subnet_mask: str | None = None
    prefix_length: int | None = None
    gateway: str | None
    # system (SSH), pve (Proxmox-Konfiguration) oder network (Netz in Nexora)
    gateway_source: str | None
    dns_servers: list[str]
    dns_source: str | None


class AssetDetailOut(BaseModel):
    asset: AssetOut
    network: NetworkSummaryOut
    parent: AssetRef | None
    children: list[AssetRef]
    connected_to: AssetRef | None = None
    connected: list[AssetRef] = []
    interfaces: list[InterfaceOut]
    addresses: list[AddressOut]
    facts: list[FactOut]


class InterfaceIn(Input):
    name: Annotated[
        str,
        StringConstraints(
            strip_whitespace=True, min_length=1, max_length=64, pattern=r"^[A-Za-z0-9._:@/-]+$"
        ),
    ]
    mac: Mac = None
    mtu: Annotated[int, Field(ge=68, le=65535)] | None = None
    vlan_ids: Annotated[list[VlanId], Field(max_length=4094, default_factory=list)]
    bridge: Opt64 = None
    description: OptText = None

    @field_validator("vlan_ids")
    @classmethod
    def _unique_sorted(cls, value: list[int]) -> list[int]:
        return sorted(set(value))


class InterfaceUpdateIn(Input):
    name: Annotated[
        str | None,
        StringConstraints(
            strip_whitespace=True, min_length=1, max_length=64, pattern=r"^[A-Za-z0-9._:@/-]+$"
        ),
    ] = None
    mac: Mac = None
    mtu: Annotated[int, Field(ge=68, le=65535)] | None = None
    vlan_ids: Annotated[list[VlanId], Field(max_length=4094)] | None = None
    bridge: Opt64 = None
    description: OptText = None

    @field_validator("name", "vlan_ids")
    @classmethod
    def _not_null(cls, value: Any) -> Any:
        if value is None:
            raise ValueError("darf nicht leer sein")
        return sorted(set(value)) if isinstance(value, list) else value


class AddressIn(Input):
    address: Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=50)]
    is_primary: bool = False


class FactIn(Input):
    value: Any

    @field_validator("value")
    @classmethod
    def _size(cls, value: Any) -> Any:
        import json

        if value is None:
            raise ValueError("darf nicht leer sein")
        if len(json.dumps(value)) > 10_000:
            raise ValueError("Wert zu groß (höchstens 10 000 Zeichen als JSON)")
        return value


FactKey = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_.]{0,63}$")]


class ChangeEventOut(BaseModel):
    id: int
    occurred_at: datetime
    object_type: str
    object_id: str
    action: str
    changes: dict[str, Any]
    source: RecordSource
    username: str | None

    @classmethod
    def of(cls, e: ChangeEvent) -> ChangeEventOut:
        return cls.model_validate(e, from_attributes=True)


# ---------------------------------------------------------------------- Netze


def _ip_address(value: str) -> str:
    import ipaddress

    try:
        return str(ipaddress.ip_address(value.strip()))
    except ValueError:
        raise ValueError(f"'{value}' ist keine gültige IP-Adresse") from None


DnsServer = Annotated[str, StringConstraints(max_length=45), AfterValidator(_ip_address)]


NetworkKind = Literal[
    "management", "server", "clients", "iot", "dmz", "guest", "vpn", "wan", "other"
]
Opt253 = Annotated[
    Annotated[str, StringConstraints(strip_whitespace=True, max_length=253)] | None,
    BeforeValidator(_blank_to_none),
]


class NetworkIn(Input):
    name: Name
    vlan_id: VlanId | None = None
    cidr: Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=50)]
    gateway: Opt50 = None
    dns_servers: Annotated[list[DnsServer], Field(max_length=6, default_factory=list)]
    purpose: OptText = None
    description: OptLongText = None
    site_id: uuid.UUID | None = None
    kind: NetworkKind | None = None
    dns_suffix: Opt253 = None
    dhcp_range: Opt100 = None
    ipv6_prefix: Opt50 = None


class NetworkUpdateIn(Input):
    name: Name | None = None
    vlan_id: VlanId | None = None
    cidr: Annotated[
        str | None, StringConstraints(strip_whitespace=True, min_length=3, max_length=50)
    ] = None
    gateway: Opt50 = None
    dns_servers: Annotated[list[DnsServer], Field(max_length=6)] | None = None
    purpose: OptText = None
    description: OptLongText = None
    site_id: uuid.UUID | None = None
    kind: NetworkKind | None = None
    dns_suffix: Opt253 = None
    dhcp_range: Opt100 = None
    ipv6_prefix: Opt50 = None

    @field_validator("name", "cidr", "dns_servers")
    @classmethod
    def _not_null(cls, value: Any) -> Any:
        if value is None:
            raise ValueError("darf nicht leer sein")
        return value


class NetworkBulkChanges(Input):
    """Felder, die sich für mehrere Netze gemeinsam setzen lassen; ``null`` leert das Feld."""

    site_id: uuid.UUID | None = None
    kind: NetworkKind | None = None
    dns_suffix: Opt253 = None


class NetworkBulkIn(Input):
    ids: list[uuid.UUID] = Field(min_length=1, max_length=200)
    changes: NetworkBulkChanges

    @field_validator("ids")
    @classmethod
    def _unique_ids(cls, value: list[uuid.UUID]) -> list[uuid.UUID]:
        if len(set(value)) != len(value):
            raise ValueError("enthält doppelte Einträge")
        return value

    @model_validator(mode="after")
    def _something_to_change(self) -> NetworkBulkIn:
        if not self.changes.model_fields_set:
            raise ValueError("changes: mindestens ein Feld angeben")
        return self


class NetworkOut(BaseModel):
    id: uuid.UUID
    name: str
    vlan_id: int | None
    cidr: str
    gateway: str | None
    dns_servers: list[str]
    purpose: str | None
    description: str | None
    site_id: uuid.UUID | None
    kind: str | None
    dns_suffix: str | None
    dhcp_range: str | None
    ipv6_prefix: str | None
    source: RecordSource
    locked_fields: list[str]
    address_count: int
    capacity: int
    version: int

    @classmethod
    def of(cls, n: Network, address_count: int) -> NetworkOut:
        import ipaddress

        net = ipaddress.ip_network(str(n.cidr))
        usable = (
            net.num_addresses - 2 if net.version == 4 and net.prefixlen <= 30 else net.num_addresses
        )
        return cls(
            id=n.id,
            name=n.name,
            vlan_id=n.vlan_id,
            cidr=str(n.cidr),
            gateway=str(n.gateway) if n.gateway is not None else None,
            dns_servers=[str(d) for d in n.dns_servers or []],
            source=n.source,
            locked_fields=list(n.locked_fields or []),
            purpose=n.purpose,
            description=n.description,
            site_id=n.site_id,
            kind=n.kind,
            dns_suffix=n.dns_suffix,
            dhcp_range=n.dhcp_range,
            ipv6_prefix=str(n.ipv6_prefix) if n.ipv6_prefix is not None else None,
            address_count=address_count,
            capacity=min(usable, 2**31 - 1),
            version=n.version,
        )


class NetworkAddressOut(BaseModel):
    address: str
    asset: AssetRef
    interface: str
    is_primary: bool


class NetworkDetailOut(BaseModel):
    network: NetworkOut
    addresses: list[NetworkAddressOut]


# ------------------------------------------------------------------------ Jobs


class JobOut(BaseModel):
    id: uuid.UUID
    kind: str
    label: str
    status: JobStatus
    payload: dict[str, Any]
    idempotent: bool
    attempts: int
    max_attempts: int
    progress: int
    cancel_requested: bool
    worker_id: str | None
    error: str | None
    result: dict[str, Any] | None
    created_at: datetime
    run_after: datetime
    started_at: datetime | None
    finished_at: datetime | None

    @classmethod
    def of(cls, job: Job, label: str) -> JobOut:
        data = {k: getattr(job, k) for k in cls.model_fields if k != "label"}
        return cls(label=label, **data)


class DeletedOut(BaseModel):
    deleted: int


class JobPage(BaseModel):
    items: list[JobOut]
    next_cursor: str | None


class JobLogOut(BaseModel):
    id: int
    logged_at: datetime
    level: str
    message: str

    @classmethod
    def of(cls, entry: JobLog) -> JobLogOut:
        return cls.model_validate(entry, from_attributes=True)


class JobDetailOut(BaseModel):
    job: JobOut
    logs: list[JobLogOut]


class JobCreateIn(Input):
    kind: Annotated[str, StringConstraints(max_length=80, pattern=r"^[a-z_.]+$")]
    payload: dict[str, Any] = Field(default_factory=dict)


class JobKindOut(BaseModel):
    kind: str
    label: str
    idempotent: bool
    manual: bool


class ScheduleOut(BaseModel):
    name: str
    kind: str
    label: str
    interval_seconds: int
    enabled: bool
    last_enqueued_at: datetime | None


class WorkerOut(BaseModel):
    worker_id: str
    hostname: str
    version: str
    started_at: datetime
    last_seen_at: datetime
    current_job_id: uuid.UUID | None


class SystemStatusOut(BaseModel):
    version: str
    workers: list[WorkerOut]
    queued_jobs: int
    running_jobs: int
    oldest_queued_seconds: float | None
    failed_jobs_24h: int
    schedules: list[ScheduleOut]


class InventorySummaryOut(BaseModel):
    assets_by_type: dict[str, int]
    networks: int
    workers_online: int
    failed_jobs_24h: int
    missing_assets: int = 0
    pending_candidates: int = 0
    failed_sources: int = 0
    unknown_clients: int = 0
    os_counts: dict[str, int] = {}
    # neuere Nexora-Version aus der letzten Prüfung
    update_available: str | None = None
    health_counts: dict[str, int] = {}
    sources: int = 0
    reports: int = 0
