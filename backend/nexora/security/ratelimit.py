"""Einfache Ratenbegrenzung im Speicher (gleitendes Fenster).

Nexora läuft als einzelner API-Prozess; ein gemeinsamer Speicher (Redis) ist
daher nicht nötig. Nach einem Neustart beginnen die Zähler neu. Die
kontobezogene Sperre liegt zusätzlich dauerhaft in der Datenbank.
"""

from __future__ import annotations

import time
from collections import deque
from collections.abc import Callable


class RateLimiter:
    def __init__(
        self,
        limit: int,
        window_seconds: float,
        clock: Callable[[], float] = time.monotonic,
        max_keys: int = 10_000,
    ) -> None:
        self._limit = limit
        self._window = window_seconds
        self._clock = clock
        self._max_keys = max_keys
        self._hits: dict[str, deque[float]] = {}

    def _prune(self, key: str, now: float) -> deque[float]:
        hits = self._hits.get(key)
        if hits is None:
            if len(self._hits) >= self._max_keys:
                self._evict(now)
            hits = self._hits[key] = deque()
        while hits and hits[0] <= now - self._window:
            hits.popleft()
        return hits

    def _evict(self, now: float) -> None:
        # Speicher begrenzen: abgelaufene Einträge entfernen, notfalls den ältesten.
        for key in [k for k, v in self._hits.items() if not v or v[-1] <= now - self._window]:
            del self._hits[key]
        if len(self._hits) >= self._max_keys:
            oldest = min(self._hits, key=lambda k: self._hits[k][-1])
            del self._hits[oldest]

    def allow(self, key: str) -> bool:
        """Registriert einen Versuch; ``False``, wenn das Limit erreicht ist."""
        now = self._clock()
        hits = self._prune(key, now)
        if len(hits) >= self._limit:
            return False
        hits.append(now)
        return True

    def retry_after(self, key: str) -> int:
        now = self._clock()
        hits = self._prune(key, now)
        if len(hits) < self._limit:
            return 0
        return max(1, int(hits[0] + self._window - now) + 1)

    def reset(self, key: str) -> None:
        self._hits.pop(key, None)
