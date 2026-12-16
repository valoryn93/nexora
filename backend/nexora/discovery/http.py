"""Kleiner, abgesicherter HTTPS-Client für die Proxmox-APIs.

Warum kein allgemeiner HTTP-Client? Bei festgelegtem Zertifikat (Pinning) muss der
Fingerabdruck geprüft sein, *bevor* das API-Token gesendet wird. Gängige Clients
bieten dafür keinen Einstiegspunkt. Dieser Client

- baut die TLS-Verbindung selbst auf und prüft den Fingerabdruck vor dem ersten Byte,
- verbindet sich nur mit vorab aufgelösten, erlaubten Adressen (kein Loopback,
  kein Link-Local, kein Multicast; verhindert SSRF und DNS-Rebinding),
- begrenzt Antwortgröße und Laufzeit,
- spricht GET (und POST nur für feste Abfragen), HTTP/1.1, ``Connection: close``.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import hmac
import ipaddress
import json
import re
import socket
import ssl
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from urllib.parse import quote, urlencode, urlsplit

from cryptography import x509

from nexora import __version__

_FINGERPRINT_RE = re.compile(r"^([0-9A-F]{2}:){31}[0-9A-F]{2}$")
_MAX_HEADER_BYTES = 64 * 1024


class DiscoveryError(Exception):
    """Allgemeiner Fehler beim Abfragen einer Quelle (Text für Menschen)."""


class AddressNotAllowed(DiscoveryError):
    pass


class CertificateMismatch(DiscoveryError):
    def __init__(self, expected: str, actual: str) -> None:
        super().__init__(
            "Das Zertifikat der Quelle hat sich geändert. "
            f"Erwartet: {expected}, erhalten: {actual}. "
            "Bitte das neue Zertifikat in der Quelle prüfen und bestätigen."
        )
        self.actual = actual


class ApiError(DiscoveryError):
    def __init__(self, status: int, message: str, path: str) -> None:
        super().__init__(message)
        self.status = status
        self.path = path


class PermissionMissing(ApiError):
    """HTTP 403: dem Token fehlt ein Recht für genau diesen Pfad."""


# ------------------------------------------------------------------ Hilfen


def normalize_fingerprint(value: str) -> str:
    """Akzeptiert ``AA:BB:…`` oder ``aabb…`` und liefert ``AA:BB:…``."""
    compact = re.sub(r"[\s:]", "", value).upper()
    if not re.fullmatch(r"[0-9A-F]{64}", compact):
        raise ValueError("Der Fingerabdruck muss ein SHA-256-Wert (64 Hex-Zeichen) sein.")
    return ":".join(compact[i : i + 2] for i in range(0, 64, 2))


def fingerprint_of(der: bytes) -> str:
    digest = hashlib.sha256(der).hexdigest().upper()
    return ":".join(digest[i : i + 2] for i in range(0, 64, 2))


@dataclass(frozen=True)
class Endpoint:
    host: str
    port: int
    tls: bool = True

    @property
    def authority(self) -> str:
        host = f"[{self.host}]" if ":" in self.host else self.host
        return f"{host}:{self.port}"

    @property
    def url(self) -> str:
        return f"{'https' if self.tls else 'http'}://{self.authority}"


def parse_base_url(value: str, default_port: int, *, allow_http: bool = False) -> Endpoint:
    """Prüft die Basis-URL. Erlaubt ist nur ``https://host[:port][/]``
    (mit ``allow_http`` auch ``http://``)."""
    raw = value.strip()
    parts = urlsplit(raw)
    allowed = ("https", "http") if allow_http else ("https",)
    if parts.scheme not in allowed:
        raise ValueError(
            "Die Adresse muss mit http:// oder https:// beginnen."
            if allow_http
            else "Die Adresse muss mit https:// beginnen."
        )
    if parts.username or parts.password:
        raise ValueError("Die Adresse darf keine Zugangsdaten enthalten.")
    if parts.path not in ("", "/") or parts.query or parts.fragment:
        raise ValueError("Die Adresse darf nur Host und Port enthalten (ohne Pfad).")
    host = (parts.hostname or "").lower()
    if not host:
        raise ValueError("Die Adresse enthält keinen Host.")
    try:
        port = parts.port or default_port
    except ValueError:
        raise ValueError("Der Port ist ungültig.") from None
    if not 1 <= port <= 65535:
        raise ValueError("Der Port ist ungültig.")
    try:
        ipaddress.ip_address(host)
    except ValueError:
        if not re.fullmatch(
            r"(?=.{1,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)*"
            r"[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?",
            host,
        ):
            raise ValueError("Der Hostname ist ungültig.") from None
    return Endpoint(host=host, port=port, tls=parts.scheme == "https")


def check_address(address: str, *, allow_loopback: bool) -> None:
    ip = ipaddress.ip_address(address)
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    if ip.is_loopback and allow_loopback:
        return
    if ip.is_loopback or ip.is_link_local or ip.is_multicast or ip.is_unspecified:
        raise AddressNotAllowed(f"Die Adresse {address} ist als Ziel nicht erlaubt.")
    if ip.is_reserved:
        raise AddressNotAllowed(f"Die Adresse {address} ist reserviert und nicht erlaubt.")


async def resolve(endpoint: Endpoint, *, allow_loopback: bool) -> str:
    """Löst den Host auf; jede gefundene Adresse muss erlaubt sein."""
    loop = asyncio.get_running_loop()
    try:
        infos = await loop.getaddrinfo(
            endpoint.host, endpoint.port, type=socket.SOCK_STREAM, proto=socket.IPPROTO_TCP
        )
    except socket.gaierror as exc:
        raise DiscoveryError(f"Der Host {endpoint.host} ist nicht auflösbar ({exc}).") from None
    addresses = list(dict.fromkeys(str(info[4][0]) for info in infos))
    if not addresses:
        raise DiscoveryError(f"Der Host {endpoint.host} ist nicht auflösbar.")
    for address in addresses:
        check_address(address, allow_loopback=allow_loopback)
    # IPv4 bevorzugen: im Homelab meist der erreichbare Weg
    addresses.sort(key=lambda a: ":" in a)
    return addresses[0]


# ------------------------------------------------------------------ Zertifikat


@dataclass(frozen=True)
class CertificateInfo:
    fingerprint: str
    subject: str
    issuer: str
    not_before: datetime
    not_after: datetime
    self_signed: bool
    trusted_by_system: bool
    system_error: str | None


def _describe(der: bytes) -> tuple[str, str, datetime, datetime]:
    cert = x509.load_der_x509_certificate(der)
    return (
        cert.subject.rfc4514_string(),
        cert.issuer.rfc4514_string(),
        cert.not_valid_before_utc,
        cert.not_valid_after_utc,
    )


def _sni(endpoint: Endpoint) -> str | None:
    try:
        ipaddress.ip_address(endpoint.host)
    except ValueError:
        return endpoint.host
    return None


def _unverified_context() -> ssl.SSLContext:
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    return ctx


def _system_context() -> ssl.SSLContext:
    ctx = ssl.create_default_context()
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    return ctx


async def _open(
    address: str, endpoint: Endpoint, ctx: ssl.SSLContext | None, limit: float
) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
    try:
        if ctx is None:
            return await asyncio.wait_for(asyncio.open_connection(address, endpoint.port), limit)
        server_hostname = endpoint.host if ctx.check_hostname else _sni(endpoint)
        return await asyncio.wait_for(
            asyncio.open_connection(
                address,
                endpoint.port,
                ssl=ctx,
                server_hostname=server_hostname or "",
                ssl_handshake_timeout=limit,
            ),
            limit,
        )
    except ssl.SSLCertVerificationError as exc:
        raise DiscoveryError(
            f"Das Zertifikat ist nicht vertrauenswürdig: {exc.verify_message}."
        ) from None
    except (TimeoutError, OSError, ssl.SSLError) as exc:
        raise DiscoveryError(
            f"Keine Verbindung zu {endpoint.url}: {exc or type(exc).__name__}"
        ) from None


async def _close(writer: asyncio.StreamWriter) -> None:
    writer.close()
    with contextlib.suppress(TimeoutError, OSError, ssl.SSLError):
        await asyncio.wait_for(writer.wait_closed(), 2)


async def probe_certificate(
    base_url: str, *, default_port: int, limit: float, allow_loopback: bool
) -> CertificateInfo:
    """Liest das Serverzertifikat, ohne Zugangsdaten zu senden."""
    try:
        endpoint = parse_base_url(base_url, default_port, allow_http=True)
    except ValueError as exc:
        raise DiscoveryError(str(exc)) from None
    if not endpoint.tls:
        raise DiscoveryError("Die Adresse nutzt kein HTTPS; es gibt kein Zertifikat.")
    address = await resolve(endpoint, allow_loopback=allow_loopback)
    _, writer = await _open(address, endpoint, _unverified_context(), limit)
    try:
        ssl_object = writer.get_extra_info("ssl_object")
        der = ssl_object.getpeercert(binary_form=True) if ssl_object else None
    finally:
        await _close(writer)
    if not der:
        raise DiscoveryError("Der Server hat kein Zertifikat geliefert.")
    subject, issuer, not_before, not_after = _describe(der)
    trusted, error = True, None
    try:
        _, writer = await _open(address, endpoint, _system_context(), limit)
        await _close(writer)
    except DiscoveryError as exc:
        trusted, error = False, str(exc)
    return CertificateInfo(
        fingerprint=fingerprint_of(der),
        subject=subject,
        issuer=issuer,
        not_before=not_before,
        not_after=not_after,
        self_signed=subject == issuer,
        trusted_by_system=trusted,
        system_error=error,
    )


# ------------------------------------------------------------------ Client


class ApiClient:
    """Anfragen an eine Geräte-API mit Token-Header und TLS-Prüfung.

    GET für alles; POST nur für feste, vom Collector vorgegebene Abfragen (z. B. die
    Vorlage von Home Assistant), nie mit Benutzereingaben."""

    def __init__(
        self,
        base_url: str,
        *,
        default_port: int,
        authorization: str,
        fingerprint: str | None,
        timeout: float,
        max_response_bytes: int,
        allow_loopback: bool = False,
        path_prefix: str = "/api2/json/",
        allow_http: bool = False,
    ) -> None:
        self._prefix = path_prefix
        try:
            self.endpoint = parse_base_url(base_url, default_port, allow_http=allow_http)
        except ValueError as exc:
            raise DiscoveryError(str(exc)) from None
        if not self.endpoint.tls and fingerprint:
            raise DiscoveryError("Ohne HTTPS lässt sich kein Zertifikat festlegen.")
        self._authorization = authorization
        self._fingerprint = normalize_fingerprint(fingerprint) if fingerprint else None
        self._timeout = timeout
        self._max = max_response_bytes
        self._allow_loopback = allow_loopback
        self._address: str | None = None

    async def get(
        self, path: str, params: dict[str, Any] | None = None, *, raw: bool = False
    ) -> Any:
        """Liefert das Feld ``data`` der JSON-Antwort (``raw``: die ganze Antwort)."""
        target = self._target(path)
        if params:
            target += "?" + urlencode(params)
        body = await self._request("GET", path, target, None)
        try:
            decoded = json.loads(body)
        except ValueError:
            raise DiscoveryError(f"Ungültige JSON-Antwort bei {path}.") from None
        if raw:
            return decoded
        if not isinstance(decoded, dict) or "data" not in decoded:
            raise DiscoveryError(f"Unerwartete Antwort bei {path}.")
        return decoded["data"]

    async def post_text(self, path: str, payload: dict[str, Any]) -> str:
        """POST mit JSON-Körper; liefert die Antwort als Text."""
        body = await self._request(
            "POST", path, self._target(path), json.dumps(payload).encode("utf-8")
        )
        try:
            return body.decode("utf-8")
        except UnicodeDecodeError:
            raise DiscoveryError(f"Ungültige Antwort bei {path}.") from None

    def _target(self, path: str) -> str:
        if not path.startswith(self._prefix) or ".." in path:
            raise ValueError(f"Pfad muss mit {self._prefix} beginnen")
        return quote(path, safe="/-_.~")

    async def _request(self, method: str, path: str, target: str, payload: bytes | None) -> bytes:
        if self._address is None:
            self._address = await resolve(self.endpoint, allow_loopback=self._allow_loopback)
        try:
            status, body = await asyncio.wait_for(
                self._exchange(target, method, payload), self._timeout
            )
        except TimeoutError:
            raise DiscoveryError(
                f"Zeitüberschreitung bei {path} ({self._timeout:.0f} s)."
            ) from None
        message = _error_message(body)
        if status == 401:
            raise ApiError(status, "Anmeldung abgelehnt: API-Token ungültig oder abgelaufen.", path)
        if status == 403:
            raise PermissionMissing(status, f"Keine Berechtigung für {path}. {message}", path)
        if status != 200:
            raise ApiError(status, f"HTTP {status} bei {path}. {message}".strip(), path)
        return body

    async def _exchange(
        self, target: str, method: str = "GET", payload: bytes | None = None
    ) -> tuple[int, bytes]:
        if self._address is None:  # pragma: no cover - von _request() gesetzt
            raise DiscoveryError("Adresse nicht aufgelöst.")
        ctx: ssl.SSLContext | None = None
        if self.endpoint.tls:
            ctx = _unverified_context() if self._fingerprint else _system_context()
        reader, writer = await _open(self._address, self.endpoint, ctx, self._timeout)
        try:
            if self._fingerprint:
                ssl_object = writer.get_extra_info("ssl_object")
                der = ssl_object.getpeercert(binary_form=True) if ssl_object else None
                actual = fingerprint_of(der) if der else "-"
                # Vor dem Senden des Tokens prüfen
                if not hmac.compare_digest(actual, self._fingerprint):
                    raise CertificateMismatch(self._fingerprint, actual)
            extra = (
                f"Content-Type: application/json\r\nContent-Length: {len(payload)}\r\n"
                if payload is not None
                else ""
            )
            request = (
                f"{method} {target} HTTP/1.1\r\n"
                f"Host: {self.endpoint.authority}\r\n"
                f"Authorization: {self._authorization}\r\n"
                "Accept: application/json\r\n"
                f"User-Agent: Nexora/{__version__}\r\n"
                f"{extra}"
                "Connection: close\r\n\r\n"
            )
            writer.write(request.encode("latin-1") + (payload or b""))
            await writer.drain()
            return await self._read_response(reader)
        except (OSError, ssl.SSLError, asyncio.IncompleteReadError) as exc:
            raise DiscoveryError(f"Verbindung zu {self.endpoint.url} unterbrochen: {exc}") from None
        finally:
            await _close(writer)

    async def _read_response(self, reader: asyncio.StreamReader) -> tuple[int, bytes]:
        head = b""
        while b"\r\n\r\n" not in head:
            chunk = await reader.read(4096)
            if not chunk:
                raise DiscoveryError("Die Verbindung wurde vor der Antwort geschlossen.")
            head += chunk
            if len(head) > _MAX_HEADER_BYTES:
                raise DiscoveryError("Antwort-Header zu groß.")
        raw_head, rest = head.split(b"\r\n\r\n", 1)
        lines = raw_head.decode("latin-1").split("\r\n")
        match = re.match(r"HTTP/1\.[01] (\d{3})", lines[0])
        if not match:
            raise DiscoveryError("Ungültige HTTP-Antwort.")
        status = int(match.group(1))
        headers: dict[str, str] = {}
        for line in lines[1:]:
            name, _, value = line.partition(":")
            headers[name.strip().lower()] = value.strip()

        if headers.get("transfer-encoding", "").lower() == "chunked":
            body = await self._read_chunked(reader, rest)
        elif "content-length" in headers:
            try:
                length = int(headers["content-length"])
            except ValueError:
                raise DiscoveryError("Ungültige Content-Length.") from None
            if length < 0 or length > self._max:
                raise DiscoveryError("Antwort zu groß.")
            body = rest + await reader.readexactly(max(0, length - len(rest)))
            body = body[:length]
        else:
            body = rest
            while chunk := await reader.read(65536):
                body += chunk
                if len(body) > self._max:
                    raise DiscoveryError("Antwort zu groß.")
        return status, body

    async def _read_chunked(self, reader: asyncio.StreamReader, buffered: bytes) -> bytes:
        """Liest eine chunked-Antwort in linearer Zeit (Lesezeiger statt Kopien)."""
        buf = bytearray(buffered)
        pos = 0
        body = bytearray()

        async def more() -> None:
            chunk = await reader.read(65536)
            if not chunk:
                raise DiscoveryError("Unvollständige Antwort (chunked).")
            buf.extend(chunk)

        while True:
            end = buf.find(b"\r\n", pos)
            while end == -1:
                if len(buf) - pos > _MAX_HEADER_BYTES:
                    raise DiscoveryError("Ungültige Antwort (chunked).")
                await more()
                end = buf.find(b"\r\n", pos)
            line = bytes(buf[pos:end])
            pos = end + 2
            try:
                size = int(line.split(b";", 1)[0].strip(), 16)
            except ValueError:
                raise DiscoveryError("Ungültige Antwort (chunked).") from None
            if size == 0:
                return bytes(body)
            if len(body) + size > self._max:
                raise DiscoveryError("Antwort zu groß.")
            while len(buf) - pos < size + 2:
                await more()
            body.extend(buf[pos : pos + size])
            pos += size + 2
            if pos > 1024 * 1024:
                del buf[:pos]
                pos = 0


def _error_message(body: bytes) -> str:
    """Kurzer Fehlertext aus einer Proxmox-Antwort (ohne Rohdaten zu übernehmen)."""
    try:
        decoded = json.loads(body)
    except ValueError:
        return ""
    if isinstance(decoded, dict):
        for key in ("message", "errors"):
            value = decoded.get(key)
            if isinstance(value, str):
                return value.strip()[:300]
            if isinstance(value, dict):
                return "; ".join(f"{k}: {v}" for k, v in value.items())[:300]
    return ""


def epoch_to_datetime(value: Any) -> datetime | None:
    try:
        return datetime.fromtimestamp(int(value), tz=UTC)
    except (TypeError, ValueError, OverflowError, OSError):
        return None


def is_fingerprint(value: str) -> bool:
    return bool(_FINGERPRINT_RE.match(value))
