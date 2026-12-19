"""SSH-Discovery verwalten: Schlüssel von Nexora, Ziele, Hostkeys, Ergebnisse übernehmen."""

from __future__ import annotations

import hmac
import ipaddress
import re
import uuid
from importlib import resources
from pathlib import Path
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from nexora.core.errors import ConflictError, NotFoundError, ValidationFailed, VersionConflict
from nexora.db.models import (
    Asset,
    AssetPackage,
    AssetType,
    Interface,
    IpAddress,
    Job,
    JobSchedule,
    RecordSource,
    SshIdentity,
    SshTarget,
    User,
)
from nexora.discovery.model import Observation
from nexora.discovery.reconcile import Reconciler
from nexora.jobs import queue
from nexora.services import audit, history
from nexora.services.secrets import SecretStore
from nexora.ssh.client import generate_identity
from nexora.ssh.collector import SshResult

KEY_PURPOSE = "ssh_private_key"
SCHEDULE_NAME = "ssh.alle"
# Typen, die per SSH abgefragt werden können (Linux-Systeme)
SSH_TYPES = (
    AssetType.PVE_NODE,
    AssetType.PBS,
    AssetType.LXC,
    AssetType.VM,
    AssetType.SERVER,
    AssetType.NAS,
    AssetType.OTHER,
)
_PUBKEY_RE = re.compile(r"^ssh-ed25519 [A-Za-z0-9+/=]{40,120}( [A-Za-z0-9@._-]{1,64})?$")


def dedupe_key(asset_id: uuid.UUID) -> str:
    return f"ssh:{asset_id}"


# ------------------------------------------------------------------ Schlüssel


async def get_identity(db: AsyncSession) -> SshIdentity | None:
    return await db.get(SshIdentity, 1)


async def create_identity(
    db: AsyncSession, store: SecretStore, actor: User, *, rotate: bool, ip: str | None = None
) -> SshIdentity:
    current = await db.get(SshIdentity, 1, with_for_update=True)
    if current is not None and not rotate:
        raise ConflictError("Es gibt bereits einen Schlüssel. Zum Ersetzen „Schlüssel wechseln“.")
    private, public, fingerprint = generate_identity()
    secret = await store.create(db, KEY_PURPOSE, private)
    old_secret = None
    if current is None:
        current = SshIdentity(id=1, public_key=public, fingerprint=fingerprint, secret_id=secret.id)
        db.add(current)
    else:
        old_secret = current.secret_id
        current.public_key = public
        current.fingerprint = fingerprint
        current.secret_id = secret.id
    await db.flush()
    if old_secret is not None:
        await store.delete(db, old_secret)
    await audit.record(
        db,
        "ssh.key_rotated" if old_secret else "ssh.key_created",
        actor=actor,
        object_type="ssh_identity",
        object_id="1",
        ip=ip,
        details={"fingerprint": fingerprint},
    )
    await db.refresh(current)
    return current


def default_source(settings_path: Path) -> str | None:
    """Adresse von Nexora aus der Installationsdatei (für from= im Setup-Skript)."""
    try:
        text = settings_path.read_text(encoding="utf-8")
    except OSError:
        return None
    match = re.search(r"^ADDRESS=(\S+)$", text, re.MULTILINE)
    if not match:
        return None
    try:
        return str(ipaddress.ip_address(match.group(1)))
    except ValueError:
        return None


def validate_source(value: str) -> str:
    try:
        if "/" in value:
            return str(ipaddress.ip_network(value.strip(), strict=False))
        return str(ipaddress.ip_address(value.strip()))
    except ValueError:
        raise ValidationFailed(
            "Die Quelladresse muss eine IP-Adresse oder ein Netz sein (z. B. 192.168.10.30)."
        ) from None


def helper_script() -> str:
    return resources.files("nexora.ssh").joinpath("files/nexora-helper").read_text("utf-8")


def setup_script(identity: SshIdentity, source: str) -> str:
    public = identity.public_key.strip()
    if not _PUBKEY_RE.match(public):
        raise ValidationFailed("Der gespeicherte öffentliche Schlüssel ist ungültig.")
    source = validate_source(source)
    template = resources.files("nexora.ssh").joinpath("files/setup.sh.template").read_text("utf-8")
    return (
        template.replace("__SOURCE__", source)
        .replace("__PUBKEY__", public)
        .replace("__HELPER__", helper_script().rstrip("\n"))
    )


def setup_token(store: SecretStore, identity: SshIdentity, source: str) -> str:
    """Token für den Abruf des Setup-Skripts; gilt nur für diesen Schlüssel und diese Adresse."""
    return store.token("ssh-setup", f"{identity.fingerprint}\0{validate_source(source)}")


def setup_token_valid(store: SecretStore, identity: SshIdentity, source: str, token: str) -> bool:
    return hmac.compare_digest(setup_token(store, identity, source), token)


# ------------------------------------------------------------------ Ziele


async def list_targets(db: AsyncSession) -> list[tuple[Asset, SshTarget | None, str | None]]:
    """Alle Linux-fähigen Assets mit SSH-Einstellung und primärer Adresse."""
    primaries = {
        asset_id: str(ipaddress.ip_interface(str(address)).ip)
        for asset_id, address in (
            await db.execute(
                select(Interface.asset_id, IpAddress.address)
                .join(IpAddress, IpAddress.interface_id == Interface.id)
                .where(IpAddress.is_primary.is_(True))
            )
        ).all()
    }
    rows = await db.execute(
        select(Asset, SshTarget)
        .outerjoin(SshTarget, SshTarget.asset_id == Asset.id)
        .where(Asset.asset_type.in_(SSH_TYPES))
        .order_by(Asset.name)
    )
    return [(asset, target, primaries.get(asset.id)) for asset, target in rows.all()]


async def primary_address(db: AsyncSession, asset_id: uuid.UUID) -> str | None:
    address = (
        await db.execute(
            select(IpAddress.address)
            .join(Interface, Interface.id == IpAddress.interface_id)
            .where(Interface.asset_id == asset_id, IpAddress.is_primary.is_(True))
        )
    ).scalar_one_or_none()
    return str(ipaddress.ip_interface(str(address)).ip) if address is not None else None


async def get_target(
    db: AsyncSession, asset_id: uuid.UUID, *, for_update: bool = False
) -> SshTarget:
    target = await db.get(SshTarget, asset_id, with_for_update=for_update)
    if target is None:
        raise NotFoundError("Für dieses Asset ist SSH nicht eingerichtet.")
    return target


async def set_enabled(
    db: AsyncSession, asset_ids: list[uuid.UUID], enabled: bool, actor: User
) -> int:
    assets = list((await db.execute(select(Asset).where(Asset.id.in_(asset_ids)))).scalars())
    if len(assets) != len(set(asset_ids)):
        raise ValidationFailed("Mindestens ein Asset gibt es nicht.")
    wrong = [a.name for a in assets if a.asset_type not in SSH_TYPES]
    if wrong:
        raise ValidationFailed(f"SSH ist für diese Assets nicht vorgesehen: {', '.join(wrong)}")
    changed = 0
    for asset in assets:
        target = await db.get(SshTarget, asset.id, with_for_update=True)
        if target is None:
            if not enabled:
                continue
            db.add(SshTarget(asset_id=asset.id, enabled=True))
        elif target.enabled != enabled:
            target.enabled = enabled
            target.version += 1
        else:
            continue
        changed += 1
    await db.flush()
    if changed:
        await audit.record(
            db,
            "ssh.targets_enabled" if enabled else "ssh.targets_disabled",
            actor=actor,
            object_type="ssh_target",
            details={"assets": [a.name for a in assets][:100]},
        )
    return changed


async def update_target(
    db: AsyncSession,
    target: SshTarget,
    data: dict[str, Any],
    *,
    expected_version: int,
    actor: User,
) -> SshTarget:
    if target.version != expected_version:
        raise VersionConflict()
    if "address" in data and data["address"] is not None:
        try:
            data["address"] = str(ipaddress.ip_address(data["address"]))
        except ValueError:
            raise ValidationFailed("Die Adresse ist keine gültige IP-Adresse.") from None
    changed = {}
    reset_key = False
    for key, value in data.items():
        old = getattr(target, key)
        if (str(old) if old is not None else None) != (str(value) if value is not None else None):
            changed[key] = {"old": history.jsonable(old), "new": value}
            setattr(target, key, value)
            reset_key |= key in ("address", "port")
    if not changed:
        return target
    if reset_key:
        # Anderes Ziel = anderer Hostkey: neu bestätigen
        target.host_key = target.host_key_fingerprint = None
        target.pending_host_key = target.pending_fingerprint = None
    target.version += 1
    await db.flush()
    await audit.record(
        db,
        "ssh.target_updated",
        actor=actor,
        object_type="ssh_target",
        object_id=target.asset_id,
        details={"changes": changed, "host_key_reset": reset_key},
    )
    await db.refresh(target)
    return target


async def confirm_host_key(
    db: AsyncSession, target: SshTarget, fingerprint: str, actor: User
) -> SshTarget:
    if not target.pending_host_key or not target.pending_fingerprint:
        raise ValidationFailed("Es liegt kein Hostkey zur Bestätigung vor.")
    if fingerprint.strip() != target.pending_fingerprint:
        raise ConflictError(
            "Der Hostkey hat sich inzwischen geändert. Bitte die Anzeige aktualisieren."
        )
    old = target.host_key_fingerprint
    target.host_key = target.pending_host_key
    target.host_key_fingerprint = target.pending_fingerprint
    target.pending_host_key = target.pending_fingerprint = None
    target.last_status = None
    target.last_message = "Hostkey bestätigt; nächste Abfrage meldet sich an."
    target.version += 1
    await db.flush()
    await audit.record(
        db,
        "ssh.host_key_confirmed",
        actor=actor,
        object_type="ssh_target",
        object_id=target.asset_id,
        details={"fingerprint": target.host_key_fingerprint, "previous": old},
    )
    return target


async def forget_host_key(db: AsyncSession, target: SshTarget, actor: User) -> SshTarget:
    old = target.host_key_fingerprint
    target.host_key = target.host_key_fingerprint = None
    target.pending_host_key = target.pending_fingerprint = None
    target.version += 1
    await db.flush()
    await audit.record(
        db,
        "ssh.host_key_forgotten",
        actor=actor,
        object_type="ssh_target",
        object_id=target.asset_id,
        details={"fingerprint": old},
    )
    return target


async def run_now(db: AsyncSession, target: SshTarget, actor: User | None) -> Job:
    if not target.enabled:
        raise ValidationFailed("SSH ist für dieses Asset ausgeschaltet.")
    job = await queue.enqueue(
        db,
        "ssh.collect",
        {"asset_id": str(target.asset_id)},
        created_by=actor.id if actor else None,
        dedupe_key=dedupe_key(target.asset_id),
        priority=-10 if actor else 0,
    )
    if job is None:
        raise ConflictError("Für dieses Asset läuft bereits eine Abfrage.")
    return job


async def enqueue_all(db: AsyncSession, actor: User | None) -> int:
    targets = list(
        (await db.execute(select(SshTarget).where(SshTarget.enabled.is_(True)))).scalars()
    )
    created = 0
    for target in targets:
        job = await queue.enqueue(
            db,
            "ssh.collect",
            {"asset_id": str(target.asset_id)},
            created_by=actor.id if actor else None,
            dedupe_key=dedupe_key(target.asset_id),
        )
        created += job is not None
    return created


async def get_schedule(db: AsyncSession) -> JobSchedule:
    schedule = await db.get(JobSchedule, SCHEDULE_NAME)
    if schedule is None:  # pragma: no cover - von der Migration angelegt
        raise NotFoundError("Zeitplan für SSH fehlt.")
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
        "ssh.interval_changed",
        actor=actor,
        object_type="job_schedule",
        object_id=SCHEDULE_NAME,
        details={"minutes": minutes},
    )
    return schedule


# ------------------------------------------------------------------ Ergebnisse


async def sync_packages(db: AsyncSession, asset: Asset, result: SshResult) -> dict[str, int] | None:
    """Gleicht den Paketbestand ab und schreibt Änderungen in die Historie."""
    if result.packages is None:
        return None
    current = {
        (p.name, p.arch): p
        for p in (
            await db.execute(select(AssetPackage).where(AssetPackage.asset_id == asset.id))
        ).scalars()
    }
    wanted = result.packages
    added = sorted(set(wanted) - set(current))
    removed = sorted(set(current) - set(wanted))
    updated = []
    for key in sorted(set(wanted) & set(current)):
        row, new = current[key], wanted[key]
        if row.version != new.version:
            updated.append(f"{key[0]} {row.version} → {new.version}")
            row.version = new.version
        row.upgradable_to = new.upgradable_to
        row.upgrade_origin = new.upgrade_origin
    for key in removed:
        await db.delete(current[key])
    for key in added:
        p = wanted[key]
        db.add(
            AssetPackage(
                asset_id=asset.id,
                name=p.name,
                arch=p.arch,
                version=p.version,
                upgradable_to=p.upgradable_to,
                upgrade_origin=p.upgrade_origin,
            )
        )
    await db.flush()
    if not current and added:
        await history.record(
            db,
            object_type="packages",
            object_id=f"{asset.id}:packages",
            asset_id=asset.id,
            action="created",
            changes={"count": len(added)},
            actor=None,
            source=RecordSource.DISCOVERY,
        )
    elif added or removed or updated:
        await history.record(
            db,
            object_type="packages",
            object_id=f"{asset.id}:packages",
            asset_id=asset.id,
            action="updated",
            changes={
                "added": [f"{n} {wanted[(n, a)].version}" for n, a in added][:100],
                "removed": [f"{n} {current[(n, a)].version}" for n, a in removed][:100],
                "updated": updated[:100],
                "counts": {"added": len(added), "removed": len(removed), "updated": len(updated)},
            },
            actor=None,
            source=RecordSource.DISCOVERY,
        )
    return {"added": len(added), "removed": len(removed), "updated": len(updated)}


async def apply_result(db: AsyncSession, asset: Asset, result: SshResult) -> dict[str, Any]:
    obs = Observation(
        external_key=f"ssh:{asset.id}",
        asset_type=asset.asset_type.value,
        name=asset.name,
        hostname=result.hostname,
        interfaces=result.interfaces,
        facts=result.facts,
    )
    changed = await Reconciler(db).apply(asset, obs)
    packages = await sync_packages(db, asset, result)
    return {"changed": changed, "packages": packages}


async def list_packages(
    db: AsyncSession, asset_id: uuid.UUID, *, q: str | None, upgradable: bool
) -> list[AssetPackage]:
    query = select(AssetPackage).where(AssetPackage.asset_id == asset_id)
    if q:
        query = query.where(AssetPackage.name.ilike(f"%{q.replace('%', '').replace('_', '')}%"))
    if upgradable:
        query = query.where(AssetPackage.upgradable_to.is_not(None))
    return list((await db.execute(query.order_by(AssetPackage.name).limit(5000))).scalars())


async def delete_target(db: AsyncSession, target: SshTarget, actor: User) -> None:
    await db.execute(delete(SshTarget).where(SshTarget.asset_id == target.asset_id))
    await audit.record(
        db, "ssh.target_deleted", actor=actor, object_type="ssh_target", object_id=target.asset_id
    )
