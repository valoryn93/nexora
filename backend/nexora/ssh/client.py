"""SSH-Verbindung mit festgelegtem Hostkey und begrenzten Befehlsausgaben."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass

import asyncssh

from nexora.discovery.http import check_address

# Bevorzugte Hostkey-Typen; der erste, den der Server anbietet, wird festgelegt.
HOST_KEY_ALGS = [
    "ssh-ed25519",
    "ecdsa-sha2-nistp256",
    "ecdsa-sha2-nistp384",
    "ecdsa-sha2-nistp521",
    "rsa-sha2-512",
    "rsa-sha2-256",
]
_ALGS_FOR_KEY = {
    "ssh-ed25519": ["ssh-ed25519"],
    "ecdsa-sha2-nistp256": ["ecdsa-sha2-nistp256"],
    "ecdsa-sha2-nistp384": ["ecdsa-sha2-nistp384"],
    "ecdsa-sha2-nistp521": ["ecdsa-sha2-nistp521"],
    "ssh-rsa": ["rsa-sha2-512", "rsa-sha2-256"],
}


class SshError(Exception):
    """Fehler bei der SSH-Abfrage (Text für Menschen)."""


class HostKeyChanged(SshError):
    def __init__(self, fingerprint: str | None) -> None:
        super().__init__(
            "Der Hostkey des Systems hat sich geändert"
            + (f" (neu: {fingerprint})" if fingerprint else "")
            + ". Bitte prüfen und neu bestätigen."
        )
        self.fingerprint = fingerprint


class AuthenticationFailed(SshError):
    pass


@dataclass(frozen=True)
class CommandResult:
    exit_status: int
    stdout: str
    stderr: str


@dataclass(frozen=True)
class HostKey:
    public_key: str  # OpenSSH-Format "typ base64"
    fingerprint: str  # "SHA256:…"


def generate_identity() -> tuple[str, str, str]:
    """Neues Ed25519-Schlüsselpaar: (privat OpenSSH, öffentlich, Fingerabdruck)."""
    key = asyncssh.generate_private_key("ssh-ed25519", comment="nexora")
    private = key.export_private_key("openssh").decode("ascii")
    public = key.export_public_key("openssh").decode("ascii").strip()
    return private, public, key.get_fingerprint("sha256")


def _host_key(key: asyncssh.SSHKey) -> HostKey:
    data = key.export_public_key("openssh").decode("ascii").split()
    return HostKey(public_key=" ".join(data[:2]), fingerprint=key.get_fingerprint("sha256"))


def parse_host_key(text: str) -> asyncssh.SSHKey:
    return asyncssh.import_public_key(text)


async def fetch_host_key(address: str, port: int, *, limit: float, allow_loopback: bool) -> HostKey:
    """Liest den Hostkey ohne Anmeldung (für die Bestätigung beim ersten Kontakt)."""
    check_address(address, allow_loopback=allow_loopback)
    try:
        key = await asyncio.wait_for(
            asyncssh.get_server_host_key(
                address, port, server_host_key_algs=HOST_KEY_ALGS, config=[]
            ),
            limit,
        )
    except (TimeoutError, OSError, asyncssh.Error) as exc:
        raise SshError(
            f"Keine SSH-Verbindung zu {address}:{port}: {exc or type(exc).__name__}"
        ) from None
    if key is None:
        raise SshError("Der Server hat keinen Hostkey geliefert.")
    return _host_key(key)


class SshSession:
    """Eine Anmeldung als Lesekonto; nur feste Befehle aus Nexora."""

    def __init__(self, conn: asyncssh.SSHClientConnection, *, timeout: float, limit: int) -> None:
        self._conn = conn
        self._timeout = timeout
        self._limit = limit

    async def run(self, command: str) -> CommandResult:
        try:
            return await asyncio.wait_for(self._run(command), self._timeout)
        except TimeoutError:
            raise SshError(f"Zeitüberschreitung bei „{command.split()[0]}“.") from None

    async def _run(self, command: str) -> CommandResult:
        async with self._conn.create_process(
            command, stdin=asyncssh.DEVNULL, encoding="utf-8", errors="replace"
        ) as process:

            async def drain(stream: asyncssh.SSHReader[str], limit: int) -> str:
                chunks: list[str] = []
                size = 0
                while True:
                    chunk = await stream.read(65536)
                    if not chunk:
                        return "".join(chunks)
                    size += len(chunk)
                    if size > limit:
                        process.close()
                        raise SshError(f"Ausgabe von „{command.split()[0]}“ ist zu groß.")
                    chunks.append(chunk)

            stdout, stderr = await asyncio.gather(
                drain(process.stdout, self._limit), drain(process.stderr, 65536)
            )
            completed = await process.wait(check=False)
        status = completed.exit_status if completed.exit_status is not None else -1
        return CommandResult(exit_status=status, stdout=stdout, stderr=stderr)


async def connect(
    address: str,
    port: int,
    *,
    username: str,
    private_key: str,
    host_key: str,
    connect_timeout: float,
    command_timeout: float,
    output_limit: int,
    allow_loopback: bool,
) -> tuple[asyncssh.SSHClientConnection, SshSession]:
    """Meldet sich an; der Hostkey muss exakt dem bestätigten entsprechen."""
    check_address(address, allow_loopback=allow_loopback)
    trusted = parse_host_key(host_key)
    algorithm = trusted.get_algorithm()
    if isinstance(algorithm, bytes):
        algorithm = algorithm.decode("ascii")
    algs = _ALGS_FOR_KEY.get(algorithm, HOST_KEY_ALGS)
    client_key = asyncssh.import_private_key(private_key)
    try:
        conn = await asyncssh.connect(
            address,
            port,
            username=username,
            client_keys=[client_key],
            known_hosts=([trusted], [], []),
            server_host_key_algs=algs,
            agent_path=None,
            agent_forwarding=False,
            config=[],
            password=None,
            preferred_auth="publickey",
            connect_timeout=connect_timeout,
            login_timeout=connect_timeout,
            keepalive_interval=30,
        )
    except asyncssh.HostKeyNotVerifiable:
        try:
            new = await fetch_host_key(
                address, port, limit=connect_timeout, allow_loopback=allow_loopback
            )
            raise HostKeyChanged(new.fingerprint) from None
        except SshError as exc:
            if isinstance(exc, HostKeyChanged):
                raise
            raise HostKeyChanged(None) from None
    except asyncssh.PermissionDenied:
        raise AuthenticationFailed(
            f"Anmeldung als {username} abgelehnt. Ist das Setup-Skript auf dem System ausgeführt "
            "und der aktuelle Schlüssel von Nexora hinterlegt?"
        ) from None
    except (TimeoutError, OSError, asyncssh.Error) as exc:
        raise SshError(
            f"Keine SSH-Verbindung zu {address}:{port}: {exc or type(exc).__name__}"
        ) from None
    return conn, SshSession(conn, timeout=command_timeout, limit=output_limit)
