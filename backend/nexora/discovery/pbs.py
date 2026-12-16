"""Proxmox Backup Server: Datastores und Sicherungsstand je Gast (Token mit Audit)."""

from __future__ import annotations

import re
from collections.abc import Awaitable, Callable
from typing import Any
from urllib.parse import quote

from nexora.discovery.http import ApiClient, ApiError, DiscoveryError, epoch_to_datetime
from nexora.discovery.model import BackupState, CollectionResult, Observation, ObservedInterface
from nexora.discovery.pve import usable_address

DEFAULT_PORT = 8007
_STORE_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9._-]{0,127}$")
_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,62}$")

Log = Callable[[str, str], Awaitable[None]]


def authorization_header(token_id: str, secret: str) -> str:
    # Anders als PVE trennt PBS Token-ID und Geheimnis mit einem Doppelpunkt.
    return f"PBSAPIToken={token_id}:{secret}"


def guest_key(backup_type: Any, backup_id: Any) -> str | None:
    kind = {"vm": "vm", "ct": "lxc"}.get(str(backup_type))
    if kind is None or not str(backup_id).isdigit():
        return None
    return f"{kind}:{int(str(backup_id))}"


class PbsCollector:
    def __init__(self, client: ApiClient, log: Log) -> None:
        self.client = client
        self.log = log
        self.complete = True
        self.warnings: list[str] = []

    async def _warn(self, message: str, *, partial: bool) -> None:
        if partial:
            self.complete = False
        self.warnings.append(message)
        await self.log(message, "warning")

    async def collect(self) -> CollectionResult:
        host = self.client.endpoint.host
        prefix = f"pbs:{host}:"
        version = await self.client.get("/api2/json/version")
        stores = await self.client.get("/api2/json/admin/datastore")
        if not isinstance(stores, list):
            raise DiscoveryError("Unerwartete Datastore-Liste.")
        facts: dict[str, Any] = {}
        if isinstance(version, dict):
            facts["pbs.version"] = f"{version.get('version', '?')}-{version.get('release', '?')}"

        usage: dict[str, dict[str, Any]] = {}
        try:
            for entry in await self.client.get("/api2/json/status/datastore-usage") or []:
                if isinstance(entry, dict) and entry.get("store"):
                    usage[str(entry["store"])] = entry
        except ApiError as exc:
            await self._warn(f"Belegung der Datastores nicht lesbar: {exc}", partial=False)

        backups: dict[str, BackupState] = {}
        newest: dict[str, int] = {}
        datastores = []
        for store_entry in stores:
            store = str(store_entry.get("store", "")) if isinstance(store_entry, dict) else ""
            if not _STORE_RE.match(store):
                continue
            info = usage.get(store, {})
            datastores.append(
                {
                    "name": store,
                    "total_bytes": info.get("total"),
                    "used_bytes": info.get("used"),
                    "avail_bytes": info.get("avail"),
                }
            )
            await self._store(store, backups, newest)
        facts["pbs.datastores"] = datastores

        interfaces = await self._interfaces()
        await self.log(
            f"PBS {facts.get('pbs.version', '?')}: {len(datastores)} Datastore(s), "
            f"Sicherungen für {len(backups)} Gäste.",
            "info",
        )
        observation = Observation(
            external_key=f"{prefix}host",
            asset_type="pbs",
            name=f"PBS {host}"[:100],
            interfaces=interfaces,
            facts=facts,
            match_addresses=[host] + [a.split("/")[0] for i in interfaces for a in i.addresses],
        )
        return CollectionResult(
            scope_prefix=prefix,
            observations=[observation],
            complete=self.complete,
            warnings=self.warnings,
            backups=backups,
        )

    async def _store(
        self, store: str, backups: dict[str, BackupState], newest: dict[str, int]
    ) -> None:
        base = f"/api2/json/admin/datastore/{quote(store, safe='')}"
        try:
            namespaces = await self.client.get(f"{base}/namespace")
            names = sorted(
                {str(n.get("ns", "")) for n in namespaces if isinstance(n, dict)}
                if isinstance(namespaces, list)
                else {""}
            ) or [""]
        except ApiError:
            names = [""]  # ältere PBS-Versionen ohne Namespaces
        for ns in names:
            try:
                params = {"ns": ns} if ns else None
                snapshots = await self.client.get(f"{base}/snapshots", params)
            except ApiError as exc:
                where = f"{store}/{ns}" if ns else store
                await self._warn(f"Sicherungen in {where} nicht lesbar: {exc}", partial=True)
                continue
            for snap in snapshots if isinstance(snapshots, list) else []:
                if not isinstance(snap, dict):
                    continue
                key = guest_key(snap.get("backup-type"), snap.get("backup-id"))
                when = snap.get("backup-time")
                if key is None or not isinstance(when, int):
                    continue
                location = f"{store}/{ns}" if ns else store
                state = backups.setdefault(key, BackupState())
                state.count += 1
                if location not in state.locations:
                    state.locations.append(location)
                if when > newest.get(key, -1):
                    newest[key] = when
                    stamp = epoch_to_datetime(when)
                    verification = snap.get("verification")
                    verify = (
                        str(verification.get("state", "none"))
                        if isinstance(verification, dict)
                        else "none"
                    )
                    state.last_at = stamp.isoformat() if stamp else None
                    state.verify = verify if verify in ("ok", "failed") else "none"
                    state.protected = bool(snap.get("protected"))
                    size = snap.get("size")
                    state.size_bytes = size if isinstance(size, int) else None
                    state.datastore = store
                    state.namespace = ns or None

    async def _interfaces(self) -> list[ObservedInterface]:
        try:
            network = await self.client.get("/api2/json/nodes/localhost/network")
        except ApiError as exc:
            await self._warn(f"Netzwerk des PBS nicht lesbar: {exc}", partial=False)
            return []
        result = []
        for entry in network if isinstance(network, list) else []:
            if not isinstance(entry, dict):
                continue
            name = str(entry.get("name") or entry.get("iface") or "")
            if name == "lo" or not _NAME_RE.match(name):
                continue
            addresses = [
                a
                for a in (usable_address(entry.get("cidr")), usable_address(entry.get("cidr6")))
                if a
            ]
            result.append(ObservedInterface(name=name, addresses=addresses))
        return sorted(result, key=lambda i: i.name)
