"""SNMP verwalten: Profile, Ziele, Gerät hinzufügen, Ergebnisse und Verbindungen übernehmen."""

from __future__ import annotations

import ipaddress
import json
import re
import uuid
from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from nexora.core.errors import ConflictError, NotFoundError, ValidationFailed, VersionConflict
from nexora.db.models import (
    Asset,
    AssetIdentity,
    AssetType,
    IdentityKind,
    Interface,
    InterfaceLink,
    IpAddress,
    Job,
    JobSchedule,
    SnmpProfile,
    SnmpTarget,
    User,
)
from nexora.discovery.model import Observation
from nexora.discovery.reconcile import Reconciler
from nexora.jobs import queue
from nexora.services import assets, audit
from nexora.services.secrets import SecretStore
from nexora.snmp.client import Credentials
from nexora.snmp.collector import SnmpResult

PURPOSE = "snmp_profile"
SCHEDULE_NAME = "snmp.alle"
SNMP_TYPES = (
    AssetType.SWITCH,
    AssetType.ACCESS_POINT,
    AssetType.ROUTER,
    AssetType.FIREWALL,
    AssetType.NAS,
    AssetType.PRINTER,
    AssetType.SERVER,
    AssetType.PVE_NODE,
    AssetType.IOT,
    AssetType.OTHER,
)
_USER_RE = re.compile(r"^[A-Za-z0-9._@-]{1,64}$")


def dedupe_key(asset_id: uuid.UUID) -> str:
    return f"snmp:{asset_id}"


# ------------------------------------------------------------------ Profile


def _validate_profile(data: dict[str, Any], *, creating: bool) -> dict[str, Any]:
    version = data.get("snmp_version")
    if version in ("1", "2c"):
        if creating and not data.get("community"):
            raise ValidationFailed(f"Für SNMP v{version} ist die Community nötig.")
        data.update(username=None, auth_protocol=None, priv_protocol=None)
    elif version == "3":
        if not _USER_RE.match(data.get("username") or ""):
            raise ValidationFailed("Für SNMP v3 ist ein gültiger Benutzername nötig.")
        if not data.get("auth_protocol"):
            raise ValidationFailed("Nexora verlangt für SNMP v3 eine Authentifizierung.")
        if data.get("priv_protocol") and not data.get("auth_protocol"):
            raise ValidationFailed("Verschlüsselung setzt Authentifizierung voraus.")
        for key, protocol in (("auth_key", "auth_protocol"), ("priv_key", "priv_protocol")):
            if creating and data.get(protocol) and len(data.get(key) or "") < 8:
                raise ValidationFailed("Schlüssel für SNMP v3 brauchen mindestens 8 Zeichen.")
    return data


def _secret_payload(data: dict[str, Any]) -> str:
    return json.dumps(
        {k: data[k] for k in ("community", "auth_key", "priv_key") if data.get(k)},
        separators=(",", ":"),
    )


async def list_profiles(db: AsyncSession) -> list[tuple[SnmpProfile, int]]:
    usage: dict[uuid.UUID, int] = {
        profile_id: int(count)
        for profile_id, count in (
            await db.execute(
                select(SnmpTarget.profile_id, func.count()).group_by(SnmpTarget.profile_id)
            )
        ).all()
    }
    rows = (await db.execute(select(SnmpProfile).order_by(SnmpProfile.name))).scalars()
    return [(p, int(usage.get(p.id, 0))) for p in rows]


async def get_profile(db: AsyncSession, profile_id: uuid.UUID) -> SnmpProfile:
    profile = await db.get(SnmpProfile, profile_id)
    if profile is None:
        raise NotFoundError("Das SNMP-Profil gibt es nicht.")
    return profile


async def create_profile(
    db: AsyncSession, data: dict[str, Any], store: SecretStore, actor: User
) -> SnmpProfile:
    data = _validate_profile(dict(data), creating=True)
    if (await db.execute(select(SnmpProfile.id).where(SnmpProfile.name == data["name"]))).first():
        raise ConflictError(f"Ein Profil „{data['name']}“ gibt es schon.")
    secret = await store.create(db, PURPOSE, _secret_payload(data))
    profile = SnmpProfile(
        name=data["name"],
        snmp_version=data["snmp_version"],
        username=data.get("username"),
        auth_protocol=data.get("auth_protocol"),
        priv_protocol=data.get("priv_protocol"),
        secret_id=secret.id,
    )
    db.add(profile)
    await db.flush()
    await audit.record(
        db,
        "snmp.profile_created",
        actor=actor,
        object_type="snmp_profile",
        object_id=profile.id,
        details={"name": profile.name, "version": profile.snmp_version},
    )
    await db.refresh(profile)
    return profile


async def update_profile(
    db: AsyncSession,
    profile: SnmpProfile,
    data: dict[str, Any],
    store: SecretStore,
    *,
    expected_version: int,
    actor: User,
) -> SnmpProfile:
    if profile.version != expected_version:
        raise VersionConflict()
    secrets_given = {k: data.pop(k) for k in ("community", "auth_key", "priv_key") if data.get(k)}
    merged = {
        "name": profile.name,
        "snmp_version": profile.snmp_version,
        "username": profile.username,
        "auth_protocol": profile.auth_protocol,
        "priv_protocol": profile.priv_protocol,
    } | data
    switched = merged["snmp_version"] != profile.snmp_version
    if switched and not secrets_given:
        raise ValidationFailed("Beim Wechsel der SNMP-Version sind neue Zugangsdaten nötig.")
    merged = _validate_profile(merged | secrets_given, creating=bool(secrets_given))
    if (
        merged["name"] != profile.name
        and (
            await db.execute(select(SnmpProfile.id).where(SnmpProfile.name == merged["name"]))
        ).first()
    ):
        raise ConflictError(f"Ein Profil „{merged['name']}“ gibt es schon.")
    if secrets_given:
        if not switched:
            old = json.loads(await store.read(db, profile.secret_id, PURPOSE))
            secrets_given = old | secrets_given
        old_id = profile.secret_id
        secret = await store.create(db, PURPOSE, _secret_payload(secrets_given))
        profile.secret_id = secret.id
        await db.flush()
        await store.delete(db, old_id)
    for key in ("name", "snmp_version", "username", "auth_protocol", "priv_protocol"):
        setattr(profile, key, merged.get(key))
    profile.version += 1
    await db.flush()
    await audit.record(
        db,
        "snmp.profile_updated",
        actor=actor,
        object_type="snmp_profile",
        object_id=profile.id,
        details={"changed": sorted(set(data) | set(secrets_given))},
    )
    await db.refresh(profile)
    return profile


async def delete_profile(
    db: AsyncSession, profile: SnmpProfile, store: SecretStore, actor: User
) -> None:
    used = (
        await db.execute(
            select(func.count()).select_from(SnmpTarget).where(SnmpTarget.profile_id == profile.id)
        )
    ).scalar_one()
    if used:
        raise ConflictError(f"Das Profil wird noch von {used} Gerät(en) verwendet.")
    secret_id = profile.secret_id
    await audit.record(
        db,
        "snmp.profile_deleted",
        actor=actor,
        object_type="snmp_profile",
        object_id=profile.id,
        details={"name": profile.name},
    )
    await db.delete(profile)
    await db.flush()
    await store.delete(db, secret_id)


async def credentials(db: AsyncSession, profile: SnmpProfile, store: SecretStore) -> Credentials:
    secret = json.loads(await store.read(db, profile.secret_id, PURPOSE))
    return Credentials(
        version=profile.snmp_version,
        community=secret.get("community"),
        username=profile.username,
        auth_protocol=profile.auth_protocol,
        auth_key=secret.get("auth_key"),
        priv_protocol=profile.priv_protocol,
        priv_key=secret.get("priv_key"),
    )


# ------------------------------------------------------------------ Ziele


async def primary_address(db: AsyncSession, asset_id: uuid.UUID) -> str | None:
    address = (
        await db.execute(
            select(IpAddress.address)
            .join(Interface, Interface.id == IpAddress.interface_id)
            .where(Interface.asset_id == asset_id, IpAddress.is_primary.is_(True))
        )
    ).scalar_one_or_none()
    return str(ipaddress.ip_interface(str(address)).ip) if address is not None else None


async def list_targets(db: AsyncSession) -> list[tuple[Asset, SnmpTarget | None, str | None]]:
    rows = await db.execute(
        select(Asset, SnmpTarget)
        .outerjoin(SnmpTarget, SnmpTarget.asset_id == Asset.id)
        .where(Asset.asset_type.in_(SNMP_TYPES) | SnmpTarget.asset_id.is_not(None))
        .order_by(Asset.name)
    )
    result = []
    for asset, target in rows.all():
        result.append((asset, target, await primary_address(db, asset.id)))
    return result


async def get_target(
    db: AsyncSession, asset_id: uuid.UUID, *, for_update: bool = False
) -> SnmpTarget:
    target = await db.get(SnmpTarget, asset_id, with_for_update=for_update)
    if target is None:
        raise NotFoundError("Für dieses Asset ist SNMP nicht eingerichtet.")
    return target


async def set_enabled(
    db: AsyncSession,
    asset_ids: list[uuid.UUID],
    enabled: bool,
    profile_id: uuid.UUID | None,
    actor: User,
) -> int:
    found = list((await db.execute(select(Asset).where(Asset.id.in_(asset_ids)))).scalars())
    if len(found) != len(set(asset_ids)):
        raise ValidationFailed("Mindestens ein Asset gibt es nicht.")
    if profile_id is not None:
        await get_profile(db, profile_id)
    changed = 0
    for asset in found:
        target = await db.get(SnmpTarget, asset.id, with_for_update=True)
        if target is None:
            if not enabled:
                continue
            if profile_id is None:
                raise ValidationFailed("Zum Einschalten ein SNMP-Profil wählen.")
            db.add(SnmpTarget(asset_id=asset.id, profile_id=profile_id, enabled=True))
        else:
            if target.enabled == enabled and (
                profile_id is None or target.profile_id == profile_id
            ):
                continue
            target.enabled = enabled
            if profile_id is not None:
                target.profile_id = profile_id
            target.version += 1
        changed += 1
    await db.flush()
    if changed:
        await audit.record(
            db,
            "snmp.targets_enabled" if enabled else "snmp.targets_disabled",
            actor=actor,
            object_type="snmp_target",
            details={"assets": [a.name for a in found][:100]},
        )
    return changed


async def update_target(
    db: AsyncSession,
    target: SnmpTarget,
    data: dict[str, Any],
    *,
    expected_version: int,
    actor: User,
) -> SnmpTarget:
    if target.version != expected_version:
        raise VersionConflict()
    if data.get("address"):
        try:
            data["address"] = str(ipaddress.ip_address(data["address"]))
        except ValueError:
            raise ValidationFailed("Die Adresse ist keine gültige IP-Adresse.") from None
    if data.get("profile_id"):
        await get_profile(db, data["profile_id"])
    for key, value in data.items():
        setattr(target, key, value)
    target.version += 1
    await db.flush()
    await audit.record(
        db,
        "snmp.target_updated",
        actor=actor,
        object_type="snmp_target",
        object_id=target.asset_id,
        details={"changed": sorted(data)},
    )
    await db.refresh(target)
    return target


async def add_device(
    db: AsyncSession,
    *,
    name: str,
    asset_type: AssetType,
    address: str,
    port: int,
    profile_id: uuid.UUID,
    actor: User,
) -> Asset:
    """Legt ein Gerät an (Asset mit Adresse) und schaltet SNMP dafür ein."""
    await get_profile(db, profile_id)
    ip = str(ipaddress.ip_address(address))
    taken = (
        await db.execute(
            select(Asset.name)
            .join(Interface, Interface.asset_id == Asset.id)
            .join(IpAddress, IpAddress.interface_id == Interface.id)
            .where(func.host(IpAddress.address) == ip)
        )
    ).first()
    if taken:
        raise ConflictError(
            f"Die Adresse {ip} gehört bereits zu „{taken[0]}“. Dort SNMP einschalten."
        )
    asset = await assets.create_asset(db, {"name": name, "asset_type": asset_type}, actor)
    interface = await assets.create_interface(db, asset, {"name": "mgmt"}, actor)
    prefix = 32 if ipaddress.ip_address(ip).version == 4 else 128
    await assets.add_address(db, interface, f"{ip}/{prefix}", True, actor)
    db.add(SnmpTarget(asset_id=asset.id, profile_id=profile_id, enabled=True, port=port))
    await db.flush()
    return asset


async def run_now(db: AsyncSession, target: SnmpTarget, actor: User | None) -> Job:
    if not target.enabled:
        raise ValidationFailed("SNMP ist für dieses Asset ausgeschaltet.")
    job = await queue.enqueue(
        db,
        "snmp.collect",
        {"asset_id": str(target.asset_id)},
        created_by=actor.id if actor else None,
        dedupe_key=dedupe_key(target.asset_id),
        priority=-10 if actor else 0,
    )
    if job is None:
        raise ConflictError("Für dieses Gerät läuft bereits eine Abfrage.")
    return job


async def enqueue_all(db: AsyncSession, actor: User | None) -> int:
    created = 0
    for target in (
        await db.execute(select(SnmpTarget).where(SnmpTarget.enabled.is_(True)))
    ).scalars():
        job = await queue.enqueue(
            db,
            "snmp.collect",
            {"asset_id": str(target.asset_id)},
            created_by=actor.id if actor else None,
            dedupe_key=dedupe_key(target.asset_id),
        )
        created += job is not None
    return created


async def get_schedule(db: AsyncSession) -> JobSchedule:
    schedule = await db.get(JobSchedule, SCHEDULE_NAME)
    if schedule is None:  # pragma: no cover - von der Migration angelegt
        raise NotFoundError("Zeitplan für SNMP fehlt.")
    return schedule


async def set_interval(db: AsyncSession, minutes: int, actor: User) -> JobSchedule:
    if minutes != 0 and not 15 <= minutes <= 10080:
        raise ValidationFailed("Das Intervall liegt zwischen 15 und 10080 Minuten (0 = manuell).")
    schedule = await get_schedule(db)
    schedule.enabled = minutes > 0
    if minutes > 0:
        schedule.interval_seconds = minutes * 60
    await db.flush()
    await audit.record(
        db,
        "snmp.interval_changed",
        actor=actor,
        object_type="job_schedule",
        object_id=SCHEDULE_NAME,
        details={"minutes": minutes},
    )
    return schedule


# ------------------------------------------------------------------ Ergebnisse


async def _resolve_remote(
    db: AsyncSession, *, mac: str | None, name: str | None, address: str | None
) -> uuid.UUID | None:
    if mac:
        owner = (
            await db.execute(
                select(AssetIdentity.asset_id).where(
                    AssetIdentity.kind == IdentityKind.MAC, AssetIdentity.value == mac
                )
            )
        ).scalar_one_or_none()
        if owner:
            return owner
        owner = (
            await db.execute(select(Interface.asset_id).where(Interface.mac == mac).limit(1))
        ).scalar_one_or_none()
        if owner:
            return owner
    if name:
        short = name.lower().split(".")[0]
        owner = (
            await db.execute(
                select(AssetIdentity.asset_id)
                .where(
                    AssetIdentity.kind == IdentityKind.HOSTNAME,
                    AssetIdentity.value.in_([name.lower(), short]),
                )
                .limit(1)
            )
        ).scalar_one_or_none()
        if owner:
            return owner
        owner = (
            await db.execute(select(Asset.id).where(func.lower(Asset.name) == short).limit(1))
        ).scalar_one_or_none()
        if owner:
            return owner
    if address:
        owner = (
            await db.execute(
                select(Interface.asset_id)
                .join(IpAddress, IpAddress.interface_id == Interface.id)
                .where(func.host(IpAddress.address) == address)
                .limit(1)
            )
        ).scalar_one_or_none()
        if owner:
            return owner
    return None


async def _remote_interface(
    db: AsyncSession, asset_id: uuid.UUID, port: str | None, mac: str | None
) -> uuid.UUID | None:
    if port:
        found = (
            await db.execute(
                select(Interface.id).where(
                    Interface.asset_id == asset_id,
                    func.lower(Interface.name) == port.lower(),
                )
            )
        ).scalar_one_or_none()
        if found:
            return found
    if mac:
        return (
            await db.execute(
                select(Interface.id)
                .where(Interface.asset_id == asset_id, Interface.mac == mac)
                .limit(1)
            )
        ).scalar_one_or_none()
    return None


async def apply_result(db: AsyncSession, asset: Asset, result: SnmpResult) -> dict[str, Any]:
    obs = Observation(
        external_key=f"snmp:{asset.id}",
        asset_type=asset.asset_type.value,
        name=asset.name,
        hostname=result.hostname,
        interfaces=result.interfaces,
        facts=result.facts,
    )
    changed = await Reconciler(db).apply(asset, obs)
    interfaces = {
        i.name: i.id
        for i in (
            await db.execute(select(Interface).where(Interface.asset_id == asset.id))
        ).scalars()
    }
    if result.complete:
        await db.execute(
            delete(InterfaceLink).where(InterfaceLink.interface_id.in_(list(interfaces.values())))
        )
    stored = resolved = 0
    seen: set[tuple[uuid.UUID, str, str]] = set()
    for link in result.links:
        interface_id = interfaces.get(link.local_interface)
        if interface_id is None or (interface_id, link.kind, link.remote_key) in seen:
            continue
        seen.add((interface_id, link.kind, link.remote_key))
        remote = await _resolve_remote(
            db,
            mac=link.remote_mac,
            name=link.remote_name if link.kind == "lldp" else None,
            address=link.remote_address,
        )
        if remote == asset.id:
            continue
        remote_iface = (
            await _remote_interface(db, remote, link.remote_port, link.remote_mac)
            if remote and link.kind == "lldp"
            else (await _remote_interface(db, remote, None, link.remote_mac) if remote else None)
        )
        db.add(
            InterfaceLink(
                interface_id=interface_id,
                kind=link.kind,
                remote_key=link.remote_key,
                remote_asset_id=remote,
                remote_interface_id=remote_iface,
                remote_name=link.remote_name,
                remote_port=link.remote_port,
                remote_description=link.remote_description,
                remote_mac=link.remote_mac,
                remote_address=link.remote_address,
                vlan_id=link.vlan_id,
                uplink=link.uplink,
            )
        )
        stored += 1
        resolved += remote is not None
    await db.flush()
    return {"changed": changed, "links": stored, "links_resolved": resolved}


async def suggestions(db: AsyncSession) -> list[dict[str, Any]]:
    """LLDP-Nachbarn mit Managementadresse, die noch kein Asset sind."""
    rows = await db.execute(
        select(InterfaceLink, Interface.name, Asset.id, Asset.name)
        .join(Interface, Interface.id == InterfaceLink.interface_id)
        .join(Asset, Asset.id == Interface.asset_id)
        .where(
            InterfaceLink.kind == "lldp",
            InterfaceLink.remote_asset_id.is_(None),
            InterfaceLink.remote_address.is_not(None),
        )
        .order_by(InterfaceLink.remote_name)
    )
    result: dict[str, dict[str, Any]] = {}
    for link, port, asset_id, asset_name in rows.all():
        address = str(link.remote_address).split("/")[0]
        entry = result.setdefault(
            address,
            {
                "address": address,
                "name": link.remote_name,
                "description": link.remote_description,
                "mac": str(link.remote_mac) if link.remote_mac else None,
                "seen_at": [],
            },
        )
        entry["seen_at"].append({"asset_id": asset_id, "asset_name": asset_name, "port": port})
    return list(result.values())


async def links_for_asset(db: AsyncSession, asset_id: uuid.UUID) -> list[dict[str, Any]]:
    """Verbindungen eines Assets: eigene Ports und wo es selbst angeschlossen ist."""
    local = await db.execute(
        select(InterfaceLink, Interface.name, Asset.name)
        .join(Interface, Interface.id == InterfaceLink.interface_id)
        .outerjoin(Asset, Asset.id == InterfaceLink.remote_asset_id)
        .where(Interface.asset_id == asset_id)
        .order_by(Interface.name)
    )
    result = [
        {
            "direction": "local",
            "kind": link.kind,
            "port": port,
            "peer_asset_id": link.remote_asset_id,
            "peer_name": peer
            or link.remote_name
            or (str(link.remote_mac) if link.remote_mac else None),
            "peer_port": link.remote_port,
            "vlan_id": link.vlan_id,
            "last_seen_at": link.last_seen_at,
        }
        for link, port, peer in local.all()
    ]
    remote = await db.execute(
        select(InterfaceLink, Interface.name, Asset.id, Asset.name)
        .join(Interface, Interface.id == InterfaceLink.interface_id)
        .join(Asset, Asset.id == Interface.asset_id)
        .where(InterfaceLink.remote_asset_id == asset_id)
        .order_by(Asset.name)
    )
    result += [
        {
            "direction": "remote",
            "kind": link.kind,
            "port": link.remote_port,
            "peer_asset_id": peer_id,
            "peer_name": peer_name,
            "peer_port": port,
            "vlan_id": link.vlan_id,
            "last_seen_at": link.last_seen_at,
        }
        for link, port, peer_id, peer_name in remote.all()
    ]
    return result
