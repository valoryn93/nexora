"""Verzeichnis der Job-Arten.

Jede Job-Art legt fest, ob sie gefahrlos wiederholt werden darf (idempotent).
Nur idempotente Jobs werden nach einem Fehler oder Worker-Ausfall automatisch
erneut eingeplant; alle anderen warten auf eine Entscheidung des Admins.
"""

from __future__ import annotations

from collections.abc import Callable, Coroutine
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from pydantic import BaseModel, ConfigDict

if TYPE_CHECKING:
    from nexora.jobs.context import JobContext

Handler = Callable[["JobContext"], Coroutine[Any, Any, dict[str, Any] | None]]


class EmptyPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")


@dataclass(frozen=True)
class JobSpec:
    kind: str
    label: str
    handler: Handler
    idempotent: bool
    max_attempts: int = 3
    payload_model: type[BaseModel] = EmptyPayload
    # Darf ein Admin den Job über die Oberfläche von Hand starten?
    manual: bool = False


_REGISTRY: dict[str, JobSpec] = {}


def register(spec: JobSpec) -> JobSpec:
    if spec.kind in _REGISTRY:
        raise ValueError(f"Job-Art {spec.kind} ist bereits registriert")
    if spec.max_attempts < 1:
        raise ValueError("max_attempts muss mindestens 1 sein")
    _REGISTRY[spec.kind] = spec
    return spec


def get(kind: str) -> JobSpec | None:
    _load_builtin()
    return _REGISTRY.get(kind)


def all_specs() -> list[JobSpec]:
    _load_builtin()
    return sorted(_REGISTRY.values(), key=lambda s: s.kind)


def _load_builtin() -> None:
    # Import registriert die eingebauten Job-Arten (einmalig).
    from nexora.jobs import discovery, maintenance, reports, scan, snmp, ssh, update  # noqa: F401
