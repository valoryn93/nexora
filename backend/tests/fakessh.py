"""Test-SSH-Server (AsyncSSH) mit festen Antworten je Befehl."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

import asyncssh

OS_RELEASE = """PRETTY_NAME="Debian GNU/Linux 13 (trixie)"
NAME="Debian GNU/Linux"
VERSION_ID="13"
VERSION_CODENAME=trixie
ID=debian
"""

DPKG = (
    "base-files\t13.8\tamd64\tii \n"
    "openssl\t3.5.1-1\tamd64\tii \n"
    "libssl3t64\t3.5.1-1\tamd64\tii \n"
    "nginx\t1.26.3-3\tamd64\tii \n"
    "tzdata\t2025b-4\tall\tii \n"
    "oldpkg\t1.0\tamd64\trc \n"
    "Böse Zeile ohne Tabs\n"
)

APT = """Listing...
openssl/stable-security 3.5.1-1+deb13u1 amd64 [upgradable from: 3.5.1-1]
libssl3t64/stable-security 3.5.1-1+deb13u1 amd64 [upgradable from: 3.5.1-1]
tzdata/stable-updates 2025c-0+deb13u1 all [upgradable from: 2025b-4]
"""

UNITS = """cron.service loaded active running Regular background program processing daemon
nginx.service loaded active running A high performance web server
ssh.service loaded active running OpenBSD Secure Shell server
backup.service loaded failed failed Nightly backup
ghost.service not-found inactive dead ghost.service
"""

UNIT_FILES = """cron.service enabled enabled
nginx.service enabled enabled
ssh.service enabled enabled
backup.service disabled enabled
"""

IP_ADDR = json.dumps(
    [
        {
            "ifname": "lo",
            "mtu": 65536,
            "address": "00:00:00:00:00:00",
            "addr_info": [
                {"family": "inet", "local": "127.0.0.1", "prefixlen": 8, "scope": "host"}
            ],
        },
        {
            "ifname": "eth0@if12",
            "mtu": 1500,
            "address": "bc:24:11:00:02:01",
            "addr_info": [
                {"family": "inet", "local": "192.168.10.40", "prefixlen": 24, "scope": "global"},
                {"family": "inet6", "local": "fe80::1", "prefixlen": 64, "scope": "link"},
            ],
        },
        {
            "ifname": "docker0",
            "mtu": 1500,
            "address": "02:42:ac:11:00:01",
            "addr_info": [
                {"family": "inet", "local": "172.17.0.1", "prefixlen": 16, "scope": "global"}
            ],
        },
    ]
)

ROUTE = json.dumps([{"dst": "default", "gateway": "192.168.10.1", "dev": "eth0"}])
RESOLV = "# Generated\nsearch lan\nnameserver 127.0.0.53\n"
RESOLVED = "nameserver 192.168.10.53\nnameserver 1.1.1.1\n"

HELPER = """#nexora-helper 1
#section ports
tcp   LISTEN 0 511 0.0.0.0:80 0.0.0.0:* users:(("nginx",pid=812,fd=6))
tcp   LISTEN 0 128 0.0.0.0:22 0.0.0.0:* users:(("sshd",pid=601,fd=3))
udp   UNCONN 0 0   127.0.0.1:323 0.0.0.0:* users:(("chronyd",pid=500,fd=5))
#section docker
{"Names":"web","Image":"nginx:1.27","State":"running","Status":"Up 2 hours","Ports":"0.0.0.0:8080->80/tcp","Labels":"com.docker.compose.project=shop,com.docker.compose.service=web"}
{"Names":"db","Image":"postgres:17","State":"exited","Status":"Exited (0) 1 day ago","Ports":"","Labels":"com.docker.compose.project=shop"}
#end
"""


def default_commands() -> dict[str, tuple[str, int]]:
    from nexora.ssh import collector as c

    return {
        c.CMD_OS: (OS_RELEASE, 0),
        c.CMD_KERNEL: ("6.12.48+deb13-amd64\n", 0),
        c.CMD_HOSTNAME: ("web01.lan\n", 0),
        c.CMD_MEMINFO: ("MemTotal:        2048000 kB\nMemFree: 1 kB\n", 0),
        c.CMD_CPUS: ("2\n", 0),
        c.CMD_DPKG: (DPKG, 0),
        c.CMD_APT: (APT, 0),
        c.CMD_UNITS: (UNITS, 0),
        c.CMD_UNIT_FILES: (UNIT_FILES, 0),
        c.CMD_IP: (IP_ADDR, 0),
        c.CMD_ROUTE: (ROUTE, 0),
        c.CMD_RESOLV: (RESOLV, 0),
        c.CMD_RESOLVED: (RESOLVED, 0),
        c.CMD_SS: ("tcp LISTEN 0 128 0.0.0.0:22 0.0.0.0:*\n", 0),
        c.CMD_HELPER: (HELPER, 0),
    }


@dataclass
class FakeSshServer:
    commands: dict[str, tuple[str, int]] = field(default_factory=default_commands)
    authorized: set[str] = field(default_factory=set)
    username: str = "nexora-ro"
    executed: list[str] = field(default_factory=list)
    auth_attempts: int = 0
    port: int = 0
    host_key: Any = None
    _server: Any = None

    @property
    def fingerprint(self) -> str:
        return str(self.host_key.get_fingerprint("sha256"))

    def authorize(self, public_key: str) -> None:
        self.authorized.add(" ".join(public_key.split()[:2]))

    async def start(self, host_key: Any = None) -> None:
        self.host_key = host_key or asyncssh.generate_private_key("ssh-ed25519")
        fake = self

        class _Server(asyncssh.SSHServer):
            def begin_auth(self, username: str) -> bool:
                return True

            def password_auth_supported(self) -> bool:
                return False

            def public_key_auth_supported(self) -> bool:
                return True

            def validate_public_key(self, username: str, key: asyncssh.SSHKey) -> bool:
                fake.auth_attempts += 1
                text = key.export_public_key("openssh").decode().split()
                return username == fake.username and " ".join(text[:2]) in fake.authorized

        async def handle(process: asyncssh.SSHServerProcess[str]) -> None:
            command = process.command or ""
            fake.executed.append(command)
            stdout, code = fake.commands.get(command, ("", 127))
            if code == 127 and command not in fake.commands:
                process.stderr.write(f"sh: {command.split()[0] if command else ''}: not found\n")
            process.stdout.write(stdout)
            process.exit(code)

        self._server = await asyncssh.create_server(
            _Server,
            "127.0.0.1",
            self.port,
            server_host_keys=[self.host_key],
            process_factory=handle,
        )
        self.port = self._server.sockets[0].getsockname()[1]

    async def restart_with_new_key(self) -> None:
        await self.stop()
        await self.start(asyncssh.generate_private_key("ssh-ed25519"))

    async def stop(self) -> None:
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()
