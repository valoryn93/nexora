"""Schlanker Client für die Releases eines GitHub-Repositorys."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx

from nexora import __version__

API_HOST = "api.github.com"
API_URL = f"https://{API_HOST}"
# Release-Dateien liegen hinter einer Weiterleitung auf diesen Hosts
DOWNLOAD_HOSTS = frozenset(
    {
        API_HOST,
        "objects.githubusercontent.com",
        "release-assets.githubusercontent.com",
        "github-releases.githubusercontent.com",
    }
)
MAX_JSON_BYTES = 2 * 1024 * 1024
MAX_NOTES_CHARS = 20_000
MAX_REDIRECTS = 5
VERSION_RE = re.compile(r"v?(\d{1,4})\.(\d{1,4})\.(\d{1,4})")
TOKEN_RE = re.compile(r"[A-Za-z0-9_]{20,255}")

# Nur für Tests: eigener Transport statt Netzwerk
transport_override: httpx.AsyncBaseTransport | None = None


class UpdateError(Exception):
    """Verständlicher Fehler beim Prüfen oder Herunterladen."""


def parse_version(value: str) -> tuple[int, int, int] | None:
    match = VERSION_RE.fullmatch(value.strip())
    if match is None:
        return None
    major, minor, patch = (int(x) for x in match.groups())
    return major, minor, patch


def is_newer(candidate: str, current: str) -> bool:
    a, b = parse_version(candidate), parse_version(current)
    return a is not None and b is not None and a > b


@dataclass(frozen=True)
class Asset:
    id: int
    name: str
    size: int


@dataclass(frozen=True)
class Release:
    version: str
    tag: str
    notes: str
    url: str | None
    published_at: str | None
    tarball: Asset | None
    checksum: Asset | None

    @property
    def installable(self) -> bool:
        return self.tarball is not None and self.checksum is not None

    def as_dict(self) -> dict[str, Any]:
        return {
            "version": self.version,
            "tag": self.tag,
            "notes": self.notes,
            "url": self.url,
            "published_at": self.published_at,
            "installable": self.installable,
        }


def _release(data: Any) -> Release:
    if not isinstance(data, dict):
        raise UpdateError("Unerwartete Antwort von GitHub.")
    tag = str(data.get("tag_name") or "")
    parsed = parse_version(tag)
    if parsed is None:
        raise UpdateError(f"Das Release „{tag[:40]}“ hat keine gültige Versionsnummer (X.Y.Z).")
    version = ".".join(map(str, parsed))
    assets: dict[str, Asset] = {}
    for item in data.get("assets") or []:
        if isinstance(item, dict) and isinstance(item.get("id"), int):
            name = str(item.get("name") or "")
            assets[name] = Asset(id=item["id"], name=name, size=int(item.get("size") or 0))
    url = data.get("html_url")
    if not (isinstance(url, str) and url.startswith("https://github.com/")):
        url = None
    published = data.get("published_at")
    return Release(
        version=version,
        tag=tag,
        notes=str(data.get("body") or "")[:MAX_NOTES_CHARS],
        url=url,
        published_at=published if isinstance(published, str) else None,
        tarball=assets.get(f"nexora-{version}.tar.gz"),
        checksum=assets.get(f"nexora-{version}.tar.gz.sha256"),
    )


def _error_for(status: int) -> UpdateError:
    if status == 401:
        return UpdateError("GitHub lehnt den Token ab (ungültig oder abgelaufen).")
    if status == 404:
        return UpdateError(
            "Repository oder Release nicht gefunden. Bei einem privaten Repository fehlt "
            "der Token oder er hat keinen Lesezugriff auf Inhalte."
        )
    if status in (403, 429):
        return UpdateError("GitHub verweigert den Zugriff oder die Abfragegrenze ist erreicht.")
    return UpdateError(f"GitHub antwortet mit Status {status}.")


class GitHubClient:
    def __init__(self, repository: str, token: str | None, *, timeout: float = 20.0) -> None:
        self.repository = repository
        self.token = token
        self.timeout = timeout

    def _client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            timeout=self.timeout,
            follow_redirects=False,
            transport=transport_override,
            headers={"User-Agent": f"Nexora/{__version__}"},
        )

    def _headers(self, url: str, accept: str) -> dict[str, str]:
        headers = {"Accept": accept, "X-GitHub-Api-Version": "2022-11-28"}
        # Den Token bekommt ausschließlich die GitHub-API, nie ein Download-Host
        if self.token and urlsplit(url).hostname == API_HOST:
            headers["Authorization"] = f"Bearer {self.token}"
        return headers

    async def _get_json(self, path: str) -> Any:
        url = f"{API_URL}/repos/{self.repository}{path}"
        try:
            async with (
                self._client() as client,
                client.stream(
                    "GET", url, headers=self._headers(url, "application/vnd.github+json")
                ) as response,
            ):
                if response.status_code != 200:
                    raise _error_for(response.status_code)
                body = bytearray()
                async for chunk in response.aiter_bytes():
                    body += chunk
                    if len(body) > MAX_JSON_BYTES:
                        raise UpdateError("Die Antwort von GitHub ist zu groß.")
        except httpx.HTTPError as exc:
            raise UpdateError(f"GitHub ist nicht erreichbar ({type(exc).__name__}).") from None
        try:
            return json.loads(body)
        except ValueError:
            raise UpdateError("GitHub liefert keine gültigen Daten.") from None

    async def latest(self) -> Release:
        return _release(await self._get_json("/releases/latest"))

    async def by_version(self, version: str) -> Release:
        if parse_version(version) is None:
            raise UpdateError("Ungültige Versionsnummer.")
        return _release(await self._get_json(f"/releases/tags/v{version}"))

    async def download(self, asset: Asset, target: Path, max_bytes: int) -> str:
        """Lädt eine Release-Datei nach ``target`` und gibt ihre SHA-256-Prüfsumme zurück."""
        if asset.size > max_bytes:
            raise UpdateError("Das Update-Paket ist größer als erlaubt.")
        url = f"{API_URL}/repos/{self.repository}/releases/assets/{asset.id}"
        digest = hashlib.sha256()
        try:
            async with self._client() as client:
                for _ in range(MAX_REDIRECTS + 1):
                    parts = urlsplit(url)
                    if parts.scheme != "https" or parts.hostname not in DOWNLOAD_HOSTS:
                        raise UpdateError("GitHub leitet auf einen unerwarteten Server um.")
                    async with client.stream(
                        "GET", url, headers=self._headers(url, "application/octet-stream")
                    ) as response:
                        if response.is_redirect:
                            url = str(response.headers.get("location") or "")
                            continue
                        if response.status_code != 200:
                            raise _error_for(response.status_code)
                        written = 0
                        with target.open("wb") as out:
                            async for chunk in response.aiter_bytes():
                                written += len(chunk)
                                if written > max_bytes:
                                    raise UpdateError("Das Update-Paket ist größer als erlaubt.")
                                digest.update(chunk)
                                out.write(chunk)
                        return digest.hexdigest()
                raise UpdateError("Zu viele Weiterleitungen beim Herunterladen.")
        except httpx.HTTPError as exc:
            raise UpdateError(f"Download fehlgeschlagen ({type(exc).__name__}).") from None
