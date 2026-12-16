"""SNMP-Lesezugriff (v2c und v3) mit pysnmp, nur GET und GETBULK."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Any, Protocol

from pyasn1.type import univ
from pysnmp.hlapi.v3arch import asyncio as hlapi
from pysnmp.proto import rfc1902, rfc1905

from nexora.discovery.http import check_address

Value = int | bytes | str | None

AUTH_PROTOCOLS = {
    "MD5": hlapi.usmHMACMD5AuthProtocol,
    "SHA": hlapi.usmHMACSHAAuthProtocol,
    "SHA-256": hlapi.usmHMAC192SHA256AuthProtocol,
    "SHA-512": hlapi.usmHMAC384SHA512AuthProtocol,
}
PRIV_PROTOCOLS = {
    "DES": hlapi.usmDESPrivProtocol,
    "AES": hlapi.usmAesCfb128Protocol,
    "AES-256": hlapi.usmAesCfb256Protocol,
}


class SnmpError(Exception):
    """Fehler bei der SNMP-Abfrage (Text für Menschen); ``raw`` enthält die Originalmeldung."""

    def __init__(self, message: str, raw: str | None = None) -> None:
        super().__init__(message)
        self.raw = raw


NO_RESPONSE = (
    "Keine Antwort per SNMP. SNMP-Geräte schweigen bei jedem Fehler, häufige Ursachen: "
    "falsche SNMP-Version (viele Drucker können nur v1, viele Geräte kein SHA-256/AES-256), "
    "falsche Community bzw. falscher v3-Benutzer, SNMP am Gerät deaktiviert, Zugriffsliste "
    "am Gerät ohne die Adresse von Nexora, Firewall zwischen den Netzen (UDP-Port 161)."
)


@dataclass(frozen=True)
class Credentials:
    version: str  # "1", "2c" oder "3"
    community: str | None = None
    username: str | None = None
    auth_protocol: str | None = None
    auth_key: str | None = None
    priv_protocol: str | None = None
    priv_key: str | None = None


class Walker(Protocol):
    async def get(self, oids: list[str]) -> dict[str, Value]: ...

    async def walk(self, oid: str) -> list[tuple[str, Value]]: ...


def convert(value: Any) -> Value:
    """pysnmp-Wert in einfache Python-Typen (int, bytes, str) umwandeln."""
    if value is None or isinstance(
        value, (rfc1905.NoSuchObject, rfc1905.NoSuchInstance, rfc1905.EndOfMibView, univ.Null)
    ):
        return None
    if isinstance(value, rfc1902.IpAddress):
        return ".".join(str(b) for b in value.asOctets())
    if isinstance(value, univ.ObjectIdentifier):
        return str(value)
    if isinstance(value, univ.OctetString):
        return bytes(value.asOctets())
    if isinstance(value, univ.Integer):
        return int(value)
    return str(value)


def _auth(credentials: Credentials) -> hlapi.CommunityData | hlapi.UsmUserData:
    if credentials.version in ("1", "2c"):
        if not credentials.community:
            raise SnmpError("Die Community fehlt.")
        # v1/v2c auf Wunsch des Admins (ältere Geräte); die Oberfläche empfiehlt v3
        model = 0 if credentials.version == "1" else 1
        return hlapi.CommunityData(credentials.community, mpModel=model)
    if not credentials.username:
        raise SnmpError("Der SNMPv3-Benutzer fehlt.")
    auth_protocol = (
        AUTH_PROTOCOLS[credentials.auth_protocol]
        if credentials.auth_protocol
        else hlapi.usmNoAuthProtocol
    )
    priv_protocol = (
        PRIV_PROTOCOLS[credentials.priv_protocol]
        if credentials.priv_protocol
        else hlapi.usmNoPrivProtocol
    )
    return hlapi.UsmUserData(
        credentials.username,
        authKey=credentials.auth_key if credentials.auth_protocol else None,
        privKey=credentials.priv_key if credentials.priv_protocol else None,
        authProtocol=auth_protocol,
        privProtocol=priv_protocol,
    )


class SnmpClient:
    """Liest ein Gerät; jede Anfrage mit Zeitlimit, Walks mit Obergrenze."""

    def __init__(
        self,
        address: str,
        port: int,
        credentials: Credentials,
        *,
        timeout: float = 3.0,
        retries: int = 1,
        max_rows: int = 50_000,
        allow_loopback: bool = False,
    ) -> None:
        check_address(address, allow_loopback=allow_loopback)
        self._address = address
        self._port = port
        self._auth = _auth(credentials)
        self._version = credentials.version
        self._timeout = timeout
        self._retries = retries
        self._max_rows = max_rows
        self._engine = hlapi.SnmpEngine()
        self._target: hlapi.UdpTransportTarget | None = None

    async def _transport(self) -> hlapi.UdpTransportTarget:
        if self._target is None:
            self._target = await hlapi.UdpTransportTarget.create(
                (self._address, self._port), timeout=self._timeout, retries=self._retries
            )
        return self._target

    def close(self) -> None:
        self._engine.close_dispatcher()

    @staticmethod
    def _check(error_indication: Any, error_status: Any) -> None:
        if error_indication:
            text = str(error_indication)
            lower = text.lower()
            if "timeout" in lower or "no snmp response" in lower:
                raise SnmpError(NO_RESPONSE, raw=text)
            if any(w in lower for w in ("digest", "unknown usm user", "decrypt", "unsupported")):
                raise SnmpError(
                    "SNMPv3-Anmeldung abgelehnt: Benutzer, Schlüssel oder Verfahren falsch.",
                    raw=text,
                )
            raise SnmpError(f"SNMP-Fehler: {text}", raw=text)
        if error_status and int(error_status) != 0:
            raise SnmpError(f"SNMP-Fehler: {error_status.prettyPrint()}", raw=str(error_status))

    async def get(self, oids: list[str]) -> dict[str, Value]:
        target = await self._transport()
        error_indication, error_status, _, var_binds = await hlapi.get_cmd(
            self._engine,
            self._auth,
            target,
            hlapi.ContextData(),
            *[hlapi.ObjectType(hlapi.ObjectIdentity(oid)) for oid in oids],
            lookupMib=False,
        )
        self._check(error_indication, error_status)
        return {str(name): convert(value) for name, value in var_binds}

    async def walk(self, oid: str) -> list[tuple[str, Value]]:
        target = await self._transport()
        rows: list[tuple[str, Value]] = []
        prefix = oid + "."
        if self._version == "1":
            # SNMPv1 kennt kein GETBULK: Tabelle zeilenweise mit GETNEXT lesen
            iterator = hlapi.walk_cmd(
                self._engine,
                self._auth,
                target,
                hlapi.ContextData(),
                hlapi.ObjectType(hlapi.ObjectIdentity(oid)),
                lexicographicMode=False,
                lookupMib=False,
            )
        else:
            iterator = hlapi.bulk_walk_cmd(
                self._engine,
                self._auth,
                target,
                hlapi.ContextData(),
                0,
                25,
                hlapi.ObjectType(hlapi.ObjectIdentity(oid)),
                lexicographicMode=False,
                lookupMib=False,
            )
        async for error_indication, error_status, _, var_binds in iterator:
            self._check(error_indication, error_status)
            for name, value in var_binds:
                text = str(name)
                if not text.startswith(prefix):
                    return rows
                rows.append((text, convert(value)))
                if len(rows) >= self._max_rows:
                    raise SnmpError(f"Zu viele Einträge unter {oid} (über {self._max_rows}).")
            await asyncio.sleep(0)
        return rows
