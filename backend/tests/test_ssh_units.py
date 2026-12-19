"""SSH ohne Datenbank: Parser, Client gegen Test-SSH-Server, Collector, Skripte."""

from __future__ import annotations

import os
import subprocess
from collections.abc import AsyncIterator
from pathlib import Path

import pytest

from nexora.discovery.http import AddressNotAllowed
from nexora.ssh import parse
from nexora.ssh.client import (
    AuthenticationFailed,
    HostKeyChanged,
    SshError,
    connect,
    fetch_host_key,
    generate_identity,
)
from nexora.ssh.collector import CMD_HELPER, SshCollector
from tests import fakessh
from tests.fakessh import FakeSshServer

# ------------------------------------------------------------------ Parser


def test_parse_os_release_and_meminfo() -> None:
    release = parse.os_release(fakessh.OS_RELEASE + "kaputt\nlower=x\n")
    assert release["PRETTY_NAME"] == "Debian GNU/Linux 13 (trixie)"
    assert "lower" not in release
    assert parse.meminfo_total("MemTotal:  1024 kB\n") == 1024 * 1024
    assert parse.meminfo_total("") is None


def test_parse_packages_and_upgrades() -> None:
    packages = parse.dpkg_packages(fakessh.DPKG)
    assert set(packages) == {
        ("base-files", "amd64"),
        ("openssl", "amd64"),
        ("libssl3t64", "amd64"),
        ("nginx", "amd64"),
        ("tzdata", "all"),
    }
    upgrades = parse.apt_upgradable(fakessh.APT)
    assert ("openssl", "amd64", "3.5.1-1+deb13u1", "stable-security") in upgrades
    parse.merge_upgrades(packages, upgrades)
    assert packages[("openssl", "amd64")].upgradable_to == "3.5.1-1+deb13u1"
    assert packages[("tzdata", "all")].upgrade_origin == "stable-updates"
    assert parse.is_security_origin("stable-security") and not parse.is_security_origin(None)


def test_parse_services() -> None:
    services = parse.services(fakessh.UNITS, fakessh.UNIT_FILES)
    names = [s["name"] for s in services]
    assert names == ["backup.service", "cron.service", "nginx.service", "ssh.service"]
    backup = services[0]
    assert backup["active"] == "failed" and backup["enabled"] == "disabled"


def test_parse_network() -> None:
    interfaces = parse.ip_interfaces(fakessh.IP_ADDR)
    assert [i["name"] for i in interfaces] == ["eth0"]
    assert interfaces[0]["addresses"] == ["192.168.10.40/24"]
    assert interfaces[0]["mac"] == "bc:24:11:00:02:01"
    assert parse.ip_interfaces("kein json") == []
    assert parse.default_gateway(fakessh.ROUTE) == "192.168.10.1"
    assert parse.default_gateway("[]") is None
    assert parse.resolv_nameservers(fakessh.RESOLVED) == ["192.168.10.53", "1.1.1.1"]
    assert parse.resolv_nameservers("nameserver fe80::1%eth0\nnameserver kaputt\n") == ["fe80::1"]


def test_parse_ports_and_helper() -> None:
    ports = parse.listening_ports(
        "tcp LISTEN 0 128 [::]:22 [::]:*\ntcp ESTAB 0 0 10.0.0.1:22 10.0.0.2:5000\n"
        "udp UNCONN 0 0 0.0.0.0:53 0.0.0.0:*\n"
    )
    assert [(p["proto"], p["port"]) for p in ports] == [("tcp", 22), ("udp", 53)]
    helper = parse.helper_output(fakessh.HELPER)
    assert helper.ok and helper.docker_available
    assert {p["process"] for p in helper.ports} == {"nginx", "sshd", "chronyd"}
    assert helper.containers[0]["name"] == "db"
    assert helper.containers[1]["compose_project"] == "shop"
    assert parse.helper_output("irgendwas").ok is False
    absent = parse.helper_output(
        "#nexora-helper 1\n#section ports\n#section docker\n#absent\n#end\n"
    )
    assert absent.ok and not absent.docker_available


# ------------------------------------------------------------------ Skripte


def test_helper_script_is_valid_shell(tmp_path: Path) -> None:
    from nexora.services import ssh as service

    helper = tmp_path / "nexora-helper"
    helper.write_text(service.helper_script())
    assert subprocess.run(["sh", "-n", str(helper)], check=False).returncode == 0
    wrong = subprocess.run(["sh", str(helper), "rm", "-rf"], capture_output=True, check=False)
    assert wrong.returncode == 64
    ok = subprocess.run(
        ["sh", str(helper), "inventory"], capture_output=True, text=True, check=False
    )
    assert ok.returncode == 0
    assert parse.helper_output(ok.stdout).ok


def test_setup_script_rendering(tmp_path: Path) -> None:
    from nexora.core.errors import ValidationFailed
    from nexora.db.models import SshIdentity
    from nexora.services import ssh as service

    _, public, fingerprint = generate_identity()
    identity = SshIdentity(public_key=public, fingerprint=fingerprint)
    script = service.setup_script(identity, "192.168.10.30")
    assert "SOURCE='192.168.10.30'" in script
    assert f"PUBKEY='{public}'" in script
    assert "#nexora-helper 1" in script and "__" not in script.replace("__HELPER__", "")
    path = tmp_path / "setup.sh"
    path.write_text(script)
    assert subprocess.run(["sh", "-n", str(path)], check=False).returncode == 0
    with pytest.raises(ValidationFailed):
        service.setup_script(identity, "192.168.10.30'; rm -rf /")
    identity.public_key = "ssh-ed25519 AAAA' && boom"
    with pytest.raises(ValidationFailed):
        service.setup_script(identity, "192.168.10.30")


def _confirm_function(script: str) -> str:
    start = script.index("confirm() {")
    return script[start : script.index("\n}\n", start) + 3]


def _run_confirm(script: str, answer: str | None, *, assume_yes: bool = False) -> int:
    """Führt confirm() mit Steuerterminal (Antwort per Terminal) oder ohne Terminal aus."""
    import pty

    body = f"ASSUME_YES={int(assume_yes)}\n{_confirm_function(script)}\nconfirm 'Frage?'\n"
    if answer is None:
        return subprocess.run(
            ["setsid", "sh", "-c", body], stdin=subprocess.DEVNULL, capture_output=True, check=False
        ).returncode
    pid, fd = pty.fork()
    if pid == 0:
        os.execvp("sh", ["sh", "-c", body])  # noqa: S606 (feste Testkommandos)
    os.read(fd, 1024)  # Frage
    os.write(fd, answer.encode())
    _, status = os.waitpid(pid, 0)
    os.close(fd)
    return os.waitstatus_to_exitcode(status)


@pytest.mark.parametrize(
    ("answer", "code"),
    [("j\n", 0), ("J\n", 0), ("ja\n", 0), ("yes\n", 0), ("n\n", 1), ("\n", 1), ("x\n", 1)],
)
def test_setup_confirmation(answer: str, code: int) -> None:
    from nexora.db.models import SshIdentity
    from nexora.services import ssh as service

    _, public, fingerprint = generate_identity()
    script = service.setup_script(
        SshIdentity(public_key=public, fingerprint=fingerprint), "192.168.10.30"
    )
    assert _run_confirm(script, answer) == code
    # ohne Terminal und ohne --yes wird nie ausgeführt; mit --yes ohne Rückfrage
    assert _run_confirm(script, None) == 1
    assert _run_confirm(script, None, assume_yes=True) == 0


def test_setup_script_options(tmp_path: Path) -> None:
    from nexora.db.models import SshIdentity
    from nexora.services import ssh as service

    _, public, fingerprint = generate_identity()
    script = service.setup_script(
        SshIdentity(public_key=public, fingerprint=fingerprint), "192.168.10.30"
    )
    assert "apt-get install -y sudo" in script and "--yes" in script
    path = tmp_path / "setup.sh"
    path.write_text(script)
    assert subprocess.run(["sh", "-n", str(path)], check=False).returncode == 0
    if os.geteuid() != 0:
        bad = subprocess.run(
            ["sh", str(path), "--yes"], capture_output=True, text=True, check=False
        )
        assert bad.returncode == 1 and "als root" in bad.stderr


def test_default_source(tmp_path: Path) -> None:
    from nexora.services import ssh as service

    conf = tmp_path / "install.conf"
    conf.write_text("HOSTNAME=nexora.lan\nADDRESS=192.168.10.30\n")
    assert service.default_source(conf) == "192.168.10.30"
    conf.write_text("ADDRESS=\n")
    assert service.default_source(conf) is None
    assert service.default_source(tmp_path / "fehlt") is None


# ------------------------------------------------------------------ Client


@pytest.fixture
async def server() -> AsyncIterator[FakeSshServer]:
    fake = FakeSshServer()
    await fake.start()
    yield fake
    await fake.stop()


@pytest.fixture
def identity() -> tuple[str, str, str]:
    return generate_identity()


async def _connect(server: FakeSshServer, private: str, host_key: str) -> tuple[object, object]:
    return await connect(
        "127.0.0.1",
        server.port,
        username="nexora-ro",
        private_key=private,
        host_key=host_key,
        connect_timeout=5,
        command_timeout=5,
        output_limit=1024 * 1024,
        allow_loopback=True,
    )


async def test_fetch_host_key(server: FakeSshServer) -> None:
    key = await fetch_host_key("127.0.0.1", server.port, limit=5, allow_loopback=True)
    assert key.fingerprint == server.fingerprint
    assert key.public_key.startswith("ssh-ed25519 ")
    assert server.auth_attempts == 0
    with pytest.raises(AddressNotAllowed):
        await fetch_host_key("127.0.0.1", server.port, limit=5, allow_loopback=False)
    with pytest.raises(SshError):
        await fetch_host_key("127.0.0.1", 1, limit=2, allow_loopback=True)


async def test_collect_with_pinned_key(
    server: FakeSshServer, identity: tuple[str, str, str]
) -> None:
    private, public, _ = identity
    server.authorize(public)
    key = await fetch_host_key("127.0.0.1", server.port, limit=5, allow_loopback=True)
    conn, session = await _connect(server, private, key.public_key)
    messages: list[str] = []

    async def log(message: str, level: str) -> None:
        messages.append(message)

    async with conn:  # type: ignore[attr-defined]
        result = await SshCollector(session, log).collect()  # type: ignore[arg-type]
    assert result.complete and result.warnings == []
    facts = result.facts
    assert facts["system.os_name"] == "Debian GNU/Linux 13 (trixie)"
    assert facts["system.memory_bytes"] == 2048000 * 1024
    assert facts["system.packages_count"] == 5
    assert facts["system.upgradable_count"] == 3 and facts["system.security_updates"] == 2
    assert facts["system.failed_services"] == 1
    assert facts["network.gateway"] == "192.168.10.1"
    assert facts["network.dns"] == ["192.168.10.53", "1.1.1.1"]
    assert facts["docker.compose_projects"] == ["shop"]
    assert facts["system.helper"] == "ok"
    assert result.hostname == "web01.lan"
    assert [i.name for i in result.interfaces] == ["eth0"]


async def test_changed_host_key_is_rejected(
    server: FakeSshServer, identity: tuple[str, str, str]
) -> None:
    private, public, _ = identity
    server.authorize(public)
    old = await fetch_host_key("127.0.0.1", server.port, limit=5, allow_loopback=True)
    await server.restart_with_new_key()
    with pytest.raises(HostKeyChanged) as excinfo:
        await _connect(server, private, old.public_key)
    assert excinfo.value.fingerprint == server.fingerprint
    assert server.auth_attempts == 0  # kein Anmeldeversuch beim falschen Server
    assert server.executed == []


async def test_unauthorized_key(server: FakeSshServer, identity: tuple[str, str, str]) -> None:
    private, _, _ = identity
    key = await fetch_host_key("127.0.0.1", server.port, limit=5, allow_loopback=True)
    with pytest.raises(AuthenticationFailed, match="Setup-Skript"):
        await _connect(server, private, key.public_key)


async def test_missing_helper_and_dpkg(
    server: FakeSshServer, identity: tuple[str, str, str]
) -> None:
    from nexora.ssh import collector as c

    private, public, _ = identity
    server.authorize(public)
    server.commands[CMD_HELPER] = ("", 1)
    server.commands[c.CMD_DPKG] = ("", 127)
    server.commands[c.CMD_OS] = ('ID=alpine\nPRETTY_NAME="Alpine"\n', 0)
    key = await fetch_host_key("127.0.0.1", server.port, limit=5, allow_loopback=True)
    conn, session = await _connect(server, private, key.public_key)

    async def log(message: str, level: str) -> None:
        return None

    async with conn:  # type: ignore[attr-defined]
        result = await SshCollector(session, log).collect()  # type: ignore[arg-type]
    assert result.complete is True  # kein Debian: fehlende Pakete sind kein Fehler
    assert result.packages is None
    assert result.facts["system.helper"] == "missing"
    assert result.facts["system.ports"][0]["port"] == 22
    assert "docker.containers" not in result.facts


async def test_output_limit(server: FakeSshServer, identity: tuple[str, str, str]) -> None:
    from nexora.ssh import collector as c

    private, public, _ = identity
    server.authorize(public)
    server.commands[c.CMD_DPKG] = ("x" * 300_000, 0)
    key = await fetch_host_key("127.0.0.1", server.port, limit=5, allow_loopback=True)
    conn, session = await connect(
        "127.0.0.1",
        server.port,
        username="nexora-ro",
        private_key=private,
        host_key=key.public_key,
        connect_timeout=5,
        command_timeout=5,
        output_limit=100_000,
        allow_loopback=True,
    )

    async def log(message: str, level: str) -> None:
        return None

    async with conn:
        with pytest.raises(SshError, match="zu groß"):
            await SshCollector(session, log).collect()


def test_virtual_interfaces_are_skipped() -> None:
    import json

    data = json.dumps(
        [
            {"ifname": "ifb0", "address": "", "addr_info": []},
            {
                "ifname": "wg0",
                "address": "",
                "addr_info": [{"local": "10.8.0.1", "prefixlen": 24, "scope": "global"}],
            },
            {"ifname": "eth1", "address": "", "addr_info": []},
        ]
    )
    assert [i["name"] for i in parse.ip_interfaces(data)] == ["wg0"]
