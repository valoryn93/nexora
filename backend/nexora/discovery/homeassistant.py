"""Home Assistant (nur lesend): Version, Integrationen, Bereiche, Geräte und Entitäten.

Home Assistant wird als *ein* Asset geführt; Geräte und Entitäten stehen als Details
an diesem Asset und werden nicht als eigene Assets angelegt.

Gelesen wird über die REST-API mit einem Long-Lived Access Token:
- ``GET /api/config``    Version, Ort, geladene Integrationen
- ``GET /api/states``    alle Entitäten mit Zustand
- ``POST /api/template`` eine fest vorgegebene Vorlage für Bereiche und Geräte
  (die REST-API kennt dafür keinen eigenen Endpunkt)
"""

from __future__ import annotations

import json
import re
from collections import Counter
from collections.abc import Awaitable, Callable
from typing import Any

from nexora.discovery.http import ApiClient, ApiError, DiscoveryError, PermissionMissing
from nexora.discovery.model import CollectionResult, Observation

DEFAULT_PORT = 8123
PATH_PREFIX = "/api/"
MAX_ENTITIES = 5000
MAX_DEVICES = 2000

# Fest vorgegeben, enthält keine Benutzereingaben.
TEMPLATE = (
    "{%- set ns = namespace(items=[]) -%}"
    "{%- for d in states | map(attribute='entity_id') | map('device_id')"
    " | reject('none') | unique -%}"
    "{%- set ns.items = ns.items + [{'id': d,"
    " 'name': device_attr(d, 'name_by_user') or device_attr(d, 'name'),"
    " 'manufacturer': device_attr(d, 'manufacturer'),"
    " 'model': device_attr(d, 'model'),"
    " 'area': area_name(d),"
    " 'entities': device_entities(d) | length}] -%}"
    "{%- endfor -%}"
    "{{ {'areas': areas() | map('area_name') | list, 'devices': ns.items} | to_json }}"
)

_ENTITY_RE = re.compile(r"^[a-z0-9_]+\.[a-z0-9_]+$")

Log = Callable[[str, str], Awaitable[None]]


def authorization_header(token_id: str, secret: str) -> str:
    # token_id ist bei Home Assistant nur eine Bezeichnung des Tokens
    del token_id
    return f"Bearer {secret}"


def _text(value: Any, length: int) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text[:length] or None


def integrations(components: Any) -> list[str]:
    """Hauptintegrationen ohne Plattform-Einträge wie ``sensor.mqtt``."""
    if not isinstance(components, list):
        return []
    return sorted({str(c) for c in components if isinstance(c, str) and "." not in c})


def entities(states: Any) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    if not isinstance(states, list):
        return rows
    for state in states:
        if not isinstance(state, dict):
            continue
        entity_id = str(state.get("entity_id", ""))
        if not _ENTITY_RE.match(entity_id):
            continue
        raw_attributes = state.get("attributes")
        attributes: dict[str, Any] = raw_attributes if isinstance(raw_attributes, dict) else {}
        rows.append(
            {
                "entity_id": entity_id,
                "name": _text(attributes.get("friendly_name"), 200),
                "domain": entity_id.split(".", 1)[0],
                "state": _text(state.get("state"), 100),
            }
        )
    rows.sort(key=lambda r: r["entity_id"])
    return rows


def devices(rendered: str) -> tuple[list[str], list[dict[str, Any]]]:
    data = json.loads(rendered)
    if not isinstance(data, dict):
        raise ValueError("Unerwartete Antwort")
    areas = sorted({a for a in (_text(x, 100) for x in data.get("areas") or []) if a})
    items: list[dict[str, Any]] = []
    for device in data.get("devices") or []:
        if not isinstance(device, dict):
            continue
        count = device.get("entities")
        items.append(
            {
                "name": _text(device.get("name"), 200) or "(ohne Namen)",
                "manufacturer": _text(device.get("manufacturer"), 100),
                "model": _text(device.get("model"), 100),
                "area": _text(device.get("area"), 100),
                "entities": count if isinstance(count, int) else 0,
            }
        )
    items.sort(key=lambda d: (d["area"] or "~", d["name"].lower()))
    return areas, items


class HomeAssistantCollector:
    def __init__(self, client: ApiClient, log: Log) -> None:
        self.client = client
        self.log = log
        self.warnings: list[str] = []
        self.complete = True

    async def collect(self) -> CollectionResult:
        host = self.client.endpoint.host
        prefix = f"homeassistant:{host}:"
        config = await self.client.get("/api/config", raw=True)
        if not isinstance(config, dict) or "version" not in config:
            raise DiscoveryError("Die Adresse liefert keine Home-Assistant-API.")
        facts: dict[str, Any] = {
            "ha.version": _text(config.get("version"), 50),
            "ha.location_name": _text(config.get("location_name"), 100),
            "ha.time_zone": _text(config.get("time_zone"), 64),
            "ha.integrations": integrations(config.get("components")),
        }
        if not self.client.endpoint.tls:
            self.warnings.append(
                "Die Verbindung zu Home Assistant ist nicht verschlüsselt (HTTP); "
                "das Token wird im Klartext übertragen."
            )

        rows = entities(await self.client.get("/api/states", raw=True))
        domains = Counter(r["domain"] for r in rows)
        facts["ha.entity_count"] = len(rows)
        facts["ha.entities_by_domain"] = dict(sorted(domains.items()))
        facts["ha.unavailable_entities"] = sum(1 for r in rows if r["state"] == "unavailable")
        if len(rows) > MAX_ENTITIES:
            self.warnings.append(
                f"{len(rows)} Entitäten; gespeichert werden die ersten {MAX_ENTITIES}."
            )
        facts["ha.entities"] = rows[:MAX_ENTITIES]

        try:
            areas, items = devices(
                await self.client.post_text("/api/template", {"template": TEMPLATE})
            )
        except PermissionMissing:
            self._partial(
                "Bereiche und Geräte: Das Token darf keine Vorlagen auswerten (Admin nötig)."
            )
        except (ApiError, ValueError) as exc:
            self._partial(f"Bereiche und Geräte nicht lesbar: {exc}")
        else:
            facts["ha.areas"] = areas
            facts["ha.devices"] = items[:MAX_DEVICES]
            facts["ha.device_count"] = len(items)

        name = facts["ha.location_name"] or "Home Assistant"
        await self.log(
            f"Home Assistant {facts['ha.version']}: {len(facts['ha.integrations'])} Integrationen, "
            f"{len(rows)} Entitäten, {facts.get('ha.device_count', '?')} Geräte.",
            "info",
        )
        observation = Observation(
            external_key=f"{prefix}instance",
            asset_type="home_assistant",
            name=f"Home Assistant {name}"[:100] if name != "Home Assistant" else name,
            facts={k: v for k, v in facts.items() if v is not None},
            match_addresses=[host],
        )
        return CollectionResult(
            scope_prefix=prefix,
            observations=[observation],
            complete=self.complete,
            warnings=self.warnings,
        )

    def _partial(self, message: str) -> None:
        self.complete = False
        self.warnings.append(message)
