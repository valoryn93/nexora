"""Abgleich der Funde einer Quelle mit dem Bestand.

Regeln
------
- Ein Fund wird über seinen stabilen Schlüssel (Identität ``external``) wiedererkannt.
- Unbekannte Funde landen in der Freigabeliste (Variante C). Ist an der Quelle
  „automatisch übernehmen“ aktiv (Variante A), wird ein Asset angelegt, sofern kein
  vorhandenes Asset über MAC- oder IP-Adresse in Frage kommt; dann entscheidet der Admin.
- Von Hand gesetzte Felder (``locked_fields``), von Hand angelegte Schnittstellen,
  Adressen und Eigenschaften überschreibt die Discovery nie.
- Nur ein vollständiger Lauf markiert Assets als „nicht mehr gesehen“ (Status
  ``missing``). Gelöscht oder archiviert wird nie automatisch.
"""

from __future__ import annotations

import ipaddress
import re
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any

from sqlalchemy import delete, false, func, select, true
from sqlalchemy.ext.asyncio import AsyncSession

from nexora.core import clock
from nexora.db.models import (
    Asset,
    AssetFact,
    AssetIdentity,
    AssetStatus,
    AssetType,
    CandidateStatus,
    DiscoveryCandidate,
    DiscoverySource,
    IdentityKind,
    Interface,
    IpAddress,
    Network,
    NetworkClient,
    RecordSource,
    User,
)
from nexora.discovery.model import (
    BackupState,
    CollectionResult,
    Observation,
    ObservedClient,
    ObservedNetwork,
)
from nexora.services import history
from nexora.services.networks import reassign_addresses

Log = Callable[[str, str], Awaitable[None]]

DISCOVERY = RecordSource.DISCOVERY
# Häufig wechselnde Werte: aktuell halten, aber nicht in die Historie schreiben
VOLATILE_FACTS = frozenset(
    {
        "pve.status",
        "backup",
        "pbs.datastores",
        "system.services",
        "system.failed_services",
        "system.ports",
        "system.packages_count",
        "system.upgradable_count",
        "system.security_updates",
        "docker.containers",
        "opnsense.interfaces",
        "snmp.uptime_seconds",
        "snmp.ports",
        "ha.entities",
        "ha.entity_count",
        "ha.entities_by_domain",
        "ha.unavailable_entities",
        "ha.devices",
        "ha.device_count",
    }
)
# Eigenschaften, für die eine Quellenart zuständig ist (nur diese entfernt sie wieder)
OWNED_FACT_PREFIXES: dict[str, tuple[str, ...]] = {
    "pve": ("pve.", "os.", "cpu.", "memory.", "disk."),
    "pbs": ("pbs.",),
    "ssh": ("system.", "docker.", "network."),
    "opnsense": ("opnsense.",),
    "snmp": ("snmp.",),
    "homeassistant": ("ha.",),
}
CLIENT_RETENTION_DAYS = 30
_GUEST_KEY = re.compile(r"^pve:[^:]+:(vm|lxc):(\d+)$")


async def _noop_log(message: str, level: str) -> None:  # pragma: no cover - Standard
    return None


@dataclass
class Summary:
    created: int = 0
    updated: int = 0
    unchanged: int = 0
    candidates_new: int = 0
    candidates_pending: int = 0
    missing: int = 0
    recovered: int = 0
    backups: int = 0
    networks_created: int = 0
    networks_updated: int = 0
    clients_unknown: int = 0
    warnings: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "created": self.created,
            "updated": self.updated,
            "unchanged": self.unchanged,
            "candidates_new": self.candidates_new,
            "candidates_pending": self.candidates_pending,
            "missing": self.missing,
            "recovered": self.recovered,
            "backups": self.backups,
            "networks_created": self.networks_created,
            "networks_updated": self.networks_updated,
            "clients_unknown": self.clients_unknown,
            "warnings": self.warnings[:50],
        }


def _source_kind(key: str) -> str:
    return key.split(":", 1)[0]


def _host(address: Any) -> str:
    return str(ipaddress.ip_interface(str(address)).ip)


class Reconciler:
    def __init__(
        self, db: AsyncSession, *, actor: User | None = None, log: Log = _noop_log
    ) -> None:
        self.db = db
        self.actor = actor
        self.log = log
        self._keys: dict[str, uuid.UUID] | None = None

    # -------------------------------------------------------------- Identitäten

    async def external_keys(self) -> dict[str, uuid.UUID]:
        if self._keys is None:
            rows = await self.db.execute(
                select(AssetIdentity.value, AssetIdentity.asset_id).where(
                    AssetIdentity.kind == IdentityKind.EXTERNAL
                )
            )
            self._keys = {value: asset_id for value, asset_id in rows.all()}
        return self._keys

    async def _attach_key(self, asset: Asset, key: str) -> None:
        keys = await self.external_keys()
        if keys.get(key) == asset.id:
            return
        if key in keys:
            raise ValueError(f"Der Fund {key} ist bereits einem anderen Asset zugeordnet.")
        self.db.add(
            AssetIdentity(
                asset_id=asset.id, kind=IdentityKind.EXTERNAL, value=key, source=DISCOVERY
            )
        )
        keys[key] = asset.id
        await self.db.flush()

    async def _identity_owner(self, kind: IdentityKind, value: str) -> uuid.UUID | None:
        return (
            await self.db.execute(
                select(AssetIdentity.asset_id).where(
                    AssetIdentity.kind == kind, AssetIdentity.value == value.lower()
                )
            )
        ).scalar_one_or_none()

    async def suggest(self, obs: Observation) -> tuple[uuid.UUID | None, str | None]:
        """Sucht ein vorhandenes Asset ohne Schlüssel, das zum Fund passt."""
        keyed = set((await self.external_keys()).values())
        for iface in obs.interfaces:
            if iface.mac:
                owner = await self._identity_owner(IdentityKind.MAC, iface.mac)
                if owner and owner not in keyed:
                    return owner, f"gleiche MAC-Adresse {iface.mac}"
        hosts = {a.split("/")[0] for i in obs.interfaces for a in i.addresses}
        hosts.update(obs.match_addresses)
        valid_hosts = []
        for value in hosts:
            try:
                valid_hosts.append(str(ipaddress.ip_address(value)))
            except ValueError:
                continue
        for host in sorted(valid_hosts):
            owners = (
                (
                    await self.db.execute(
                        select(Interface.asset_id)
                        .join(IpAddress, IpAddress.interface_id == Interface.id)
                        .where(func.host(IpAddress.address) == host)
                    )
                )
                .scalars()
                .all()
            )
            for owner in owners:
                if owner not in keyed or _source_kind(obs.external_key) == "pbs":
                    return owner, f"gleiche IP-Adresse {host}"
        if obs.hostname:
            owner = await self._identity_owner(IdentityKind.HOSTNAME, obs.hostname)
            if owner and owner not in keyed:
                return owner, f"gleicher Hostname {obs.hostname}"
        return None, None

    # -------------------------------------------------------------- Lauf

    async def run(self, source: DiscoverySource, result: CollectionResult) -> Summary:
        summary = Summary(warnings=list(result.warnings))
        keys = await self.external_keys()
        seen: set[str] = set()
        for obs in result.observations:
            if not obs.external_key.startswith(result.scope_prefix):
                summary.warnings.append(
                    f"Fund außerhalb des Bereichs ignoriert: {obs.external_key}"
                )
                continue
            seen.add(obs.external_key)
            asset_id = keys.get(obs.external_key)
            if asset_id is not None:
                asset = await self.db.get(Asset, asset_id, with_for_update=True)
                if asset is not None:
                    was_missing = asset.status == AssetStatus.MISSING
                    changed = await self.apply(asset, obs)
                    summary.recovered += was_missing
                    if changed:
                        summary.updated += 1
                    else:
                        summary.unchanged += 1
                    await self._drop_candidate(obs.external_key)
                    continue
            suggested, reason = await self.suggest(obs)
            if source.auto_accept and suggested is None:
                await self.create_from(obs)
                await self._drop_candidate(obs.external_key)
                summary.created += 1
                continue
            new = await self._upsert_candidate(source, obs, suggested, reason)
            summary.candidates_new += new

        if result.complete:
            summary.missing = await self._mark_missing(result.scope_prefix, seen)
            await self.db.execute(
                delete(DiscoveryCandidate).where(
                    DiscoveryCandidate.source_id == source.id,
                    DiscoveryCandidate.status == CandidateStatus.PENDING,
                    DiscoveryCandidate.external_key.not_in(seen) if seen else true(),
                )
            )
        if result.backups is not None:
            summary.backups = await self._apply_backups(
                result.backups, complete=result.complete, summary=summary
            )
        if result.networks is not None:
            await self.sync_networks(result.networks, summary)
        if result.clients is not None:
            summary.clients_unknown = await self.sync_clients(source, result.clients)
        await reassign_addresses(self.db)
        summary.candidates_pending = (
            await self.db.execute(
                select(func.count())
                .select_from(DiscoveryCandidate)
                .where(
                    DiscoveryCandidate.source_id == source.id,
                    DiscoveryCandidate.status == CandidateStatus.PENDING,
                )
            )
        ).scalar_one()
        return summary

    async def _drop_candidate(self, key: str) -> None:
        await self.db.execute(
            delete(DiscoveryCandidate).where(DiscoveryCandidate.external_key == key)
        )

    async def _upsert_candidate(
        self,
        source: DiscoverySource,
        obs: Observation,
        suggested: uuid.UUID | None,
        reason: str | None,
    ) -> int:
        candidate = (
            await self.db.execute(
                select(DiscoveryCandidate)
                .where(DiscoveryCandidate.external_key == obs.external_key)
                .with_for_update()
            )
        ).scalar_one_or_none()
        data = obs.model_dump(mode="json")
        if candidate is None:
            self.db.add(
                DiscoveryCandidate(
                    source_id=source.id,
                    external_key=obs.external_key,
                    asset_type=obs.asset_type,
                    name=obs.name,
                    observation=data,
                    suggested_asset_id=suggested,
                    suggestion_reason=reason,
                )
            )
            await self.db.flush()
            await self.log(f"Neuer Fund zur Freigabe: {obs.name} ({obs.external_key})", "info")
            return 1
        candidate.source_id = source.id
        candidate.asset_type = obs.asset_type
        candidate.name = obs.name
        candidate.observation = data
        candidate.suggested_asset_id = suggested
        candidate.suggestion_reason = reason
        candidate.last_seen_at = clock.utcnow()
        return 0

    async def _mark_missing(self, prefix: str, seen: set[str]) -> int:
        keys = await self.external_keys()
        missing = 0
        for key, asset_id in sorted(keys.items()):
            if not key.startswith(prefix) or key in seen:
                continue
            asset = await self.db.get(Asset, asset_id, with_for_update=True)
            if asset is None or asset.status != AssetStatus.ACTIVE:
                continue
            asset.status = AssetStatus.MISSING
            asset.version += 1
            await history.record(
                self.db,
                object_type="asset",
                object_id=asset.id,
                asset_id=asset.id,
                action="updated",
                changes={"status": {"old": "active", "new": "missing"}},
                actor=None,
                source=DISCOVERY,
            )
            await self.log(f"Nicht mehr gefunden: {asset.name} ({key})", "warning")
            missing += 1
        return missing

    # -------------------------------------------------------------- Anlegen/Abgleichen

    async def create_from(self, obs: Observation) -> Asset:
        try:
            asset_type = AssetType(obs.asset_type)
        except ValueError:
            asset_type = AssetType.OTHER
        asset = Asset(
            name=obs.name,
            asset_type=asset_type,
            source=DISCOVERY,
            locked_fields=[],
            last_seen_at=clock.utcnow(),
        )
        self.db.add(asset)
        await self.db.flush()
        await self._attach_key(asset, obs.external_key)
        await history.record(
            self.db,
            object_type="asset",
            object_id=asset.id,
            asset_id=asset.id,
            action="created",
            changes={"name": obs.name, "asset_type": asset_type.value, "key": obs.external_key},
            actor=self.actor,
            source=DISCOVERY,
        )
        await self.apply(asset, obs)
        await self.adopt_guests(asset, obs)
        await self.log(f"Asset angelegt: {obs.name} ({obs.external_key})", "info")
        return asset

    async def link(self, asset: Asset, obs: Observation) -> None:
        await self._attach_key(asset, obs.external_key)
        await history.record(
            self.db,
            object_type="asset",
            object_id=asset.id,
            asset_id=asset.id,
            action="updated",
            changes={"linked": {"old": None, "new": obs.external_key}},
            actor=self.actor,
            source=DISCOVERY,
        )
        await self.apply(asset, obs)
        await self.adopt_guests(asset, obs)

    async def adopt_guests(self, node: Asset, obs: Observation) -> int:
        """Ordnet bereits erfasste Gäste eines Proxmox-Knotens sofort dem Knoten unter.

        Greift beim Übernehmen oder Zuordnen eines Knotens, damit Gäste, die vor dem
        Knoten aufgenommen wurden, nicht erst beim nächsten Lauf eingeordnet werden.
        """
        match = re.match(r"^(pve:[^:]+:)node:(.+)$", obs.external_key)
        if match is None:
            return 0
        prefix, node_name = match.groups()
        guest_ids = [
            asset_id
            for key, asset_id in (await self.external_keys()).items()
            if re.match(rf"^{re.escape(prefix)}(vm|lxc):\d+$", key) and asset_id != node.id
        ]
        if not guest_ids:
            return 0
        on_node = set(
            (
                await self.db.execute(
                    select(AssetFact.asset_id).where(
                        AssetFact.asset_id.in_(guest_ids),
                        AssetFact.key == "pve.node",
                        AssetFact.value == func.to_jsonb(node_name),
                    )
                )
            ).scalars()
        )
        adopted = 0
        for asset_id in sorted(on_node):
            guest = await self.db.get(Asset, asset_id, with_for_update=True)
            if guest is None or "parent_id" in guest.locked_fields:
                continue
            diff = history.apply_changes(guest, {"parent_id": node.id})
            if not diff:
                continue
            guest.version += 1
            await history.record(
                self.db,
                object_type="asset",
                object_id=guest.id,
                asset_id=guest.id,
                action="updated",
                changes=diff,
                actor=self.actor,
                source=DISCOVERY,
            )
            adopted += 1
        if adopted:
            await self.log(f"{adopted} Gäste dem Knoten {node.name} untergeordnet.", "info")
        await self.db.flush()
        return adopted

    async def apply(self, asset: Asset, obs: Observation) -> bool:
        """Überträgt einen Fund auf ein Asset. Liefert True bei Änderungen."""
        kind = _source_kind(obs.external_key)
        identities = [k for k, v in (await self.external_keys()).items() if v == asset.id]
        # Ein PBS, das als Gast läuft, beschreibt die PVE-Quelle; PBS liefert nur Eigenschaften.
        # Ebenso SSH: Name, Netz und Einordnung kommen dann aus Proxmox.
        secondary = kind in ("pbs", "ssh", "snmp") and any(
            k != obs.external_key for k in identities
        )

        changes: dict[str, Any] = {}
        if not secondary:
            # SSH und SNMP ändern den Namen nicht (von Hand oder aus einer Quelle vergeben)
            wanted: dict[str, Any] = {} if kind in ("ssh", "snmp") else {"name": obs.name}
            if obs.hostname and await self._hostname_free(asset, obs.hostname):
                wanted["hostname"] = obs.hostname
            if obs.parent_key:
                parent_id = (await self.external_keys()).get(obs.parent_key)
                if parent_id is not None and parent_id != asset.id:
                    wanted["parent_id"] = parent_id
            for name in list(wanted):
                if name in asset.locked_fields:
                    wanted.pop(name)
            changes = history.apply_changes(asset, wanted)
            if "hostname" in changes:
                await self._replace_identity(
                    asset, IdentityKind.HOSTNAME, changes["hostname"]["old"], obs.hostname
                )
        if asset.status == AssetStatus.MISSING:
            changes["status"] = {"old": "missing", "new": "active"}
            asset.status = AssetStatus.ACTIVE
        asset.last_seen_at = clock.utcnow()
        if changes:
            asset.version += 1
            await history.record(
                self.db,
                object_type="asset",
                object_id=asset.id,
                asset_id=asset.id,
                action="updated",
                changes=changes,
                actor=self.actor,
                source=DISCOVERY,
            )
        changed = bool(changes)
        if not secondary:
            changed |= await self._sync_interfaces(asset, obs)
        changed |= await self._sync_facts(asset, obs.facts, OWNED_FACT_PREFIXES.get(kind, ()))
        await self.db.flush()
        return changed

    async def _hostname_free(self, asset: Asset, hostname: str) -> bool:
        owner = await self._identity_owner(IdentityKind.HOSTNAME, hostname)
        if owner is not None and owner != asset.id:
            await self.log(
                f"Hostname {hostname} gehört bereits zu einem anderen Asset; "
                f"bei {asset.name} nicht übernommen.",
                "warning",
            )
            return False
        return True

    async def _replace_identity(
        self, asset: Asset, kind: IdentityKind, old: str | None, new: str | None
    ) -> None:
        if old:
            await self.db.execute(
                delete(AssetIdentity).where(
                    AssetIdentity.asset_id == asset.id,
                    AssetIdentity.kind == kind,
                    AssetIdentity.value == old.lower(),
                )
            )
        if new and await self._identity_owner(kind, new) is None:
            self.db.add(
                AssetIdentity(asset_id=asset.id, kind=kind, value=new.lower(), source=DISCOVERY)
            )
            await self.db.flush()

    async def _sync_interfaces(self, asset: Asset, obs: Observation) -> bool:
        existing = {
            i.name: i
            for i in (
                await self.db.execute(select(Interface).where(Interface.asset_id == asset.id))
            ).scalars()
        }
        changed = False
        observed_names = set()
        for observed in obs.interfaces:
            observed_names.add(observed.name)
            iface = existing.get(observed.name)
            if iface is not None and iface.source == RecordSource.MANUAL:
                continue  # von Hand gepflegt: Vorrang
            values = {
                "mac": observed.mac,
                "bridge": observed.bridge,
                "vlan_ids": observed.vlan_ids,
                "mtu": observed.mtu,
                "description": observed.description,
            }
            if iface is None:
                iface = Interface(asset_id=asset.id, name=observed.name, source=DISCOVERY, **values)
                self.db.add(iface)
                await self.db.flush()
                await history.record(
                    self.db,
                    object_type="interface",
                    object_id=iface.id,
                    asset_id=asset.id,
                    action="created",
                    changes={"name": observed.name}
                    | {k: v for k, v in values.items() if v not in (None, [])},
                    actor=self.actor,
                    source=DISCOVERY,
                )
                changed = True
                old_mac = None
            else:
                old_mac = str(iface.mac) if iface.mac else None
                diff = history.apply_changes(iface, values)
                if diff:
                    await history.record(
                        self.db,
                        object_type="interface",
                        object_id=iface.id,
                        asset_id=asset.id,
                        action="updated",
                        changes=diff,
                        actor=self.actor,
                        source=DISCOVERY,
                    )
                    changed = True
            if old_mac != observed.mac:
                await self._sync_mac(asset, old_mac, observed.mac)
            changed |= await self._sync_addresses(asset, iface, observed.addresses)

        for name, iface in existing.items():
            if iface.source == DISCOVERY and name not in observed_names:
                if iface.mac:
                    await self._sync_mac(asset, str(iface.mac), None)
                await history.record(
                    self.db,
                    object_type="interface",
                    object_id=iface.id,
                    asset_id=asset.id,
                    action="deleted",
                    changes={"name": name},
                    actor=self.actor,
                    source=DISCOVERY,
                )
                await self.db.delete(iface)
                changed = True
        await self.db.flush()
        await self._ensure_primary(asset)
        return changed

    async def _sync_mac(self, asset: Asset, old: str | None, new: str | None) -> None:
        if old:
            await self.db.execute(
                delete(AssetIdentity).where(
                    AssetIdentity.asset_id == asset.id,
                    AssetIdentity.kind == IdentityKind.MAC,
                    AssetIdentity.value == old.lower(),
                    AssetIdentity.source == DISCOVERY,
                )
            )
        if new:
            owner = await self._identity_owner(IdentityKind.MAC, new)
            if owner is None:
                self.db.add(
                    AssetIdentity(
                        asset_id=asset.id, kind=IdentityKind.MAC, value=new, source=DISCOVERY
                    )
                )
                await self.db.flush()
            elif owner != asset.id:
                await self.log(
                    f"MAC-Adresse {new} ist bereits einem anderen Asset zugeordnet "
                    f"(bei {asset.name} nur an der Schnittstelle vermerkt).",
                    "warning",
                )

    async def _sync_addresses(self, asset: Asset, iface: Interface, wanted: list[str]) -> bool:
        current = list(
            (
                await self.db.execute(select(IpAddress).where(IpAddress.interface_id == iface.id))
            ).scalars()
        )
        normalized = {str(ipaddress.ip_interface(a)) for a in wanted}
        have = {str(ipaddress.ip_interface(str(a.address))): a for a in current}
        changed = False
        for address in sorted(normalized - set(have)):
            row = IpAddress(interface_id=iface.id, address=address, source=DISCOVERY)
            self.db.add(row)
            await self.db.flush()
            await history.record(
                self.db,
                object_type="ip_address",
                object_id=row.id,
                asset_id=asset.id,
                action="created",
                changes={"address": address, "interface": iface.name},
                actor=self.actor,
                source=DISCOVERY,
            )
            changed = True
        for text, row in have.items():
            if row.source == DISCOVERY and text not in normalized:
                await history.record(
                    self.db,
                    object_type="ip_address",
                    object_id=row.id,
                    asset_id=asset.id,
                    action="deleted",
                    changes={"address": text, "interface": iface.name},
                    actor=self.actor,
                    source=DISCOVERY,
                )
                await self.db.delete(row)
                changed = True
        return changed

    async def _ensure_primary(self, asset: Asset) -> None:
        rows: list[tuple[IpAddress, str]] = [
            (row[0], row[1])
            for row in (
                await self.db.execute(
                    select(IpAddress, Interface.name)
                    .join(Interface, IpAddress.interface_id == Interface.id)
                    .where(Interface.asset_id == asset.id)
                )
            ).all()
        ]
        if not rows or any(address.is_primary for address, _ in rows):
            return

        def rank(item: tuple[IpAddress, str]) -> tuple[int, str, str]:
            address, name = item
            ip = ipaddress.ip_interface(str(address.address)).ip
            return (0 if ip.version == 4 else 1, name, str(ip))

        best = min(rows, key=rank)[0]
        best.is_primary = True

    async def _sync_facts(
        self, asset: Asset, facts: dict[str, Any], owned: tuple[str, ...]
    ) -> bool:
        existing = {
            f.key: f
            for f in (
                await self.db.execute(select(AssetFact).where(AssetFact.asset_id == asset.id))
            ).scalars()
        }
        changed = False
        now = clock.utcnow()
        for key, value in facts.items():
            value = history.jsonable(value)
            fact = existing.get(key)
            if fact is not None and fact.source == RecordSource.MANUAL:
                continue
            if fact is None:
                self.db.add(
                    AssetFact(
                        asset_id=asset.id, key=key, value=value, source=DISCOVERY, collected_at=now
                    )
                )
                old = None
            else:
                old = fact.value
                fact.collected_at = now
                if old == value:
                    continue
                fact.value = value
            if key not in VOLATILE_FACTS:
                await history.record(
                    self.db,
                    object_type="fact",
                    object_id=f"{asset.id}:{key}",
                    asset_id=asset.id,
                    action="updated" if old is not None else "created",
                    changes={key: {"old": old, "new": value}},
                    actor=self.actor,
                    source=DISCOVERY,
                )
                changed = True
        for key, fact in existing.items():
            if fact.source == DISCOVERY and key not in facts and owned and key.startswith(owned):
                await self.db.delete(fact)
                if key not in VOLATILE_FACTS:
                    await history.record(
                        self.db,
                        object_type="fact",
                        object_id=f"{asset.id}:{key}",
                        asset_id=asset.id,
                        action="deleted",
                        changes={key: {"old": fact.value, "new": None}},
                        actor=self.actor,
                        source=DISCOVERY,
                    )
                    changed = True
        return changed

    # -------------------------------------------------------------- Netze und Clients

    async def sync_networks(self, networks: list[ObservedNetwork], summary: Summary) -> None:
        """Legt fehlende Netze an und hält von der Discovery angelegte aktuell.

        Von Hand angelegte Netze bleiben unberührt; an Discovery-Netzen gelten
        von Hand geänderte Felder (``locked_fields``) als gesperrt.
        """
        for observed in networks:
            cidr = str(ipaddress.ip_network(observed.cidr, strict=False))
            network = (
                await self.db.execute(select(Network).where(Network.cidr == cidr).with_for_update())
            ).scalar_one_or_none()
            values: dict[str, Any] = {
                "name": observed.name,
                "vlan_id": observed.vlan_id,
                "gateway": observed.gateway,
            }
            if network is None:
                network = Network(cidr=cidr, source=DISCOVERY, locked_fields=[], **values)
                self.db.add(network)
                await self.db.flush()
                await history.record(
                    self.db,
                    object_type="network",
                    object_id=network.id,
                    action="created",
                    changes={"cidr": cidr} | {k: v for k, v in values.items() if v is not None},
                    actor=self.actor,
                    source=DISCOVERY,
                )
                summary.networks_created += 1
                await self.log(f"Netz angelegt: {observed.name} ({cidr})", "info")
                continue
            if network.source != DISCOVERY:
                continue
            wanted = {k: v for k, v in values.items() if k not in network.locked_fields}
            diff = history.apply_changes(network, wanted)
            if diff:
                network.version += 1
                await history.record(
                    self.db,
                    object_type="network",
                    object_id=network.id,
                    action="updated",
                    changes=diff,
                    actor=self.actor,
                    source=DISCOVERY,
                )
                summary.networks_updated += 1
        await self.db.flush()

    async def sync_clients(self, source: DiscoverySource, clients: list[ObservedClient]) -> int:
        """Aktualisiert die Liste der Netzwerk-Clients; liefert die Zahl unbekannter Geräte."""
        now = clock.utcnow()
        owners = {
            value: asset_id
            for value, asset_id in (
                await self.db.execute(
                    select(AssetIdentity.value, AssetIdentity.asset_id).where(
                        AssetIdentity.kind == IdentityKind.MAC
                    )
                )
            ).all()
        }
        existing = {
            str(c.mac): c
            for c in (
                await self.db.execute(
                    select(NetworkClient).where(
                        NetworkClient.mac.in_([c.mac for c in clients]) if clients else false()
                    )
                )
            ).scalars()
        }
        for observed in clients:
            row = existing.get(observed.mac)
            if row is None:
                row = NetworkClient(mac=observed.mac, first_seen_at=now, seen_via=observed.seen_via)
                self.db.add(row)
            row.address = observed.address or row.address
            row.hostname = observed.hostname or row.hostname
            row.vendor = observed.vendor or row.vendor
            row.interface = observed.interface or row.interface
            row.seen_via = observed.seen_via
            row.source_id = source.id
            row.asset_id = owners.get(observed.mac)
            row.last_seen_at = now
        await self.db.flush()
        # Zuordnung auch für Clients, die diesmal nicht gesehen wurden (Asset neu angelegt)
        for row in (
            await self.db.execute(select(NetworkClient).where(NetworkClient.asset_id.is_(None)))
        ).scalars():
            owner = owners.get(str(row.mac))
            if owner is not None:
                row.asset_id = owner
        await self.db.execute(
            delete(NetworkClient).where(
                NetworkClient.last_seen_at < now - timedelta(days=CLIENT_RETENTION_DAYS)
            )
        )
        await self.db.flush()
        return int(
            (
                await self.db.execute(
                    select(func.count())
                    .select_from(NetworkClient)
                    .where(NetworkClient.asset_id.is_(None), NetworkClient.ignored.is_(False))
                )
            ).scalar_one()
        )

    # -------------------------------------------------------------- Sicherungen

    async def _apply_backups(
        self, backups: dict[str, BackupState], *, complete: bool, summary: Summary
    ) -> int:
        """Schreibt den Sicherungsstand (Eigenschaft ``backup``) an jeden PVE-Gast."""
        guests: dict[str, list[uuid.UUID]] = {}
        for key, asset_id in (await self.external_keys()).items():
            match = _GUEST_KEY.match(key)
            if match:
                guests.setdefault(f"{match.group(1)}:{int(match.group(2))}", []).append(asset_id)
        checked_at = clock.utcnow().isoformat()
        updated = 0
        for short, asset_ids in sorted(guests.items()):
            state = backups.get(short)
            if state is None and not complete:
                continue  # Teil der Sicherungen nicht lesbar: keinen falschen Stand melden
            if len(asset_ids) > 1:
                summary.warnings.append(
                    f"Sicherung {short} ist mehreren Proxmox-Bereichen zuzuordnen; übersprungen."
                )
                continue
            asset = await self.db.get(Asset, asset_ids[0])
            if asset is None:
                continue
            value = (state or BackupState()).model_dump(mode="json") | {"checked_at": checked_at}
            await self._sync_facts(asset, {"backup": value}, ())
            updated += 1
        return updated
