"""SNMP ohne Datenbank: Collector gegen aufgezeichnete Daten und gegen ein echtes snmpd."""

from __future__ import annotations

import asyncio
import shutil
import socket
import subprocess
from collections.abc import Iterator
from pathlib import Path

import pytest

from nexora.discovery.http import AddressNotAllowed
from nexora.snmp import collector as c
from nexora.snmp.client import Credentials, SnmpClient, SnmpError, convert
from nexora.snmp.collector import SnmpCollector, guess_type, identify, mac, text
from tests.fakesnmp import FakeWalker, switch_data


async def _log(message: str, level: str) -> None:
    return None


def test_helpers() -> None:
    assert text(b"Keller\x00Rack") == "Keller Rack"
    assert text(None) is None and text(b"   ") is None
    assert mac(bytes([0xBC, 0x24, 0x11, 0, 0, 1])) == "bc:24:11:00:00:01"
    assert mac(b"\0" * 6) is None and mac(b"BC-24-11-00-00-01") == "bc:24:11:00:00:01"
    assert guess_type("Ubiquiti UniFi UAP-AC-Lite", None) == "access_point"
    assert guess_type("OPNsense 25.1", "1.3") == "firewall"
    assert guess_type("JetStream TL-SG2008", "1.3") == "switch"
    assert guess_type(None, None) == "other"
    assert convert(None) is None


async def test_switch_collection() -> None:
    result = await SnmpCollector(FakeWalker(switch_data()), _log).collect()
    assert result.complete and result.hostname == "sw-keller"
    facts = result.facts
    assert facts["snmp.location"] == "Keller Rack" and facts["snmp.uptime_seconds"] == 3600
    assert facts["snmp.vlans"] == {"1": "default", "10": "Server"}
    names = [i.name for i in result.interfaces]
    assert names == [f"Gi1/0/{i}" for i in range(1, 9)] + ["vlan1"]  # ohne Loopback
    port1 = result.interfaces[0]
    assert port1.mac == "50:d4:f7:00:00:01" and port1.description == "Port 1"
    assert port1.vlan_ids == [1] and result.interfaces[2].vlan_ids == [10]
    assert result.interfaces[-1].addresses == ["192.168.10.5/24"]
    ports = {p["name"]: p for p in facts["snmp.ports"]}
    assert ports["Gi1/0/1"]["oper"] == "up" and ports["Gi1/0/8"]["oper"] == "down"
    assert ports["Gi1/0/1"]["speed_mbps"] == 1000

    lldp = [link for link in result.links if link.kind == "lldp"]
    assert [
        (link.local_interface, link.remote_name, link.remote_port, link.remote_address)
        for link in lldp
    ] == [
        ("Gi1/0/1", "pve1", "enp1s0", "192.168.10.2"),
        ("Gi1/0/2", "ap-flur", "eth0", "192.168.10.6"),
    ]
    assert lldp[0].remote_mac == "bc:24:11:aa:00:01" and lldp[0].remote_key.startswith("bc:24")
    fdb = {
        (link.local_interface, link.remote_mac, link.vlan_id)
        for link in result.links
        if link.kind == "fdb"
    }
    # Port 1 ist Uplink (LLDP, viele MACs), die eigene MAC (self) zählt nicht
    assert fdb == {("Gi1/0/3", "bc:24:11:00:02:01", 10), ("Gi1/0/4", "aa:bb:cc:00:00:04", 10)}
    assert facts["snmp.fdb_entries"] == 17


async def test_bridge_mib_fallback_and_partial() -> None:
    data = {k: v for k, v in switch_data().items() if not k.startswith("1.3.6.1.2.1.17.7")}
    data[f"{c.FDB_PORT}.170.187.204.0.0.5"] = 5
    data[f"{c.FDB_STATUS}.170.187.204.0.0.5"] = 3
    walker = FakeWalker(data, fail={c.IF_DESCR, c.LLDP_REM})
    result = await SnmpCollector(walker, _log).collect()
    assert result.complete is False  # Schnittstellen fehlen
    walker = FakeWalker(data, fail={c.LLDP_REM})
    result = await SnmpCollector(walker, _log, read_fdb=True).collect()
    assert result.complete is True
    assert [(link.local_interface, link.remote_mac) for link in result.links] == [
        ("Gi1/0/5", "aa:bb:cc:00:00:05")
    ]
    walker = FakeWalker(data)
    result = await SnmpCollector(walker, _log, read_fdb=False).collect()
    assert c.FDB_PORT not in walker.walked and c.QFDB_PORT not in walker.walked


async def test_identify() -> None:
    info = await identify(FakeWalker(switch_data()))
    assert info == {
        "sys_name": "sw-keller",
        "sys_descr": "Managed Switch TL-SG2008 1.0",
        "sys_object_id": "1.3.6.1.4.1.11863.1.1.1",
        "suggested_type": "switch",
    }


def test_client_rejects_forbidden_addresses_and_bad_credentials() -> None:
    with pytest.raises(AddressNotAllowed):
        SnmpClient("127.0.0.1", 161, Credentials("2c", community="x"))
    with pytest.raises(SnmpError):
        SnmpClient("192.168.10.5", 161, Credentials("2c"))
    with pytest.raises(SnmpError):
        SnmpClient("192.168.10.5", 161, Credentials("3"))


# ------------------------------------------------------------------ echtes snmpd


def _free_udp_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.bind(("127.0.0.1", 0))
        port: int = sock.getsockname()[1]
        return port


@pytest.fixture(scope="module")
def snmpd(tmp_path_factory: pytest.TempPathFactory) -> Iterator[int]:
    binary = shutil.which("snmpd") or (
        "/usr/sbin/snmpd" if Path("/usr/sbin/snmpd").exists() else None
    )
    if binary is None:
        pytest.skip("snmpd nicht installiert")
    directory = tmp_path_factory.mktemp("snmpd")
    port = _free_udp_port()
    conf = directory / "snmpd.conf"
    conf.write_text(
        "rocommunity geheim123 127.0.0.1\n"
        "createUser nexora SHA-256 authpass12345 AES privpass12345\n"
        "rouser nexora priv\n"
        "sysName test-snmpd\n"
        "sysLocation Testlabor\n"
    )
    process = subprocess.Popen(
        [
            binary,
            "-f",
            "-C",
            "-c",
            str(conf),
            "-Lf",
            str(directory / "log"),
            "-p",
            str(directory / "pid"),
            f"udp:127.0.0.1:{port}",
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        for _ in range(50):
            if (directory / "log").exists() and "NET-SNMP version" in (
                directory / "log"
            ).read_text():
                break
            asyncio.run(asyncio.sleep(0.1))
        yield port
    finally:
        process.terminate()
        process.wait(timeout=5)


@pytest.mark.parametrize(
    "credentials",
    [
        Credentials("1", community="geheim123"),
        Credentials("2c", community="geheim123"),
        Credentials(
            "3",
            username="nexora",
            auth_protocol="SHA-256",
            auth_key="authpass12345",
            priv_protocol="AES",
            priv_key="privpass12345",
        ),
    ],
    ids=["v1", "v2c", "v3"],
)
async def test_real_snmpd(snmpd: int, credentials: Credentials) -> None:
    client = SnmpClient("127.0.0.1", snmpd, credentials, timeout=2, retries=1, allow_loopback=True)
    try:
        result = await SnmpCollector(client, _log).collect()
    finally:
        client.close()
    assert result.hostname == "test-snmpd"
    assert result.facts["snmp.location"] == "Testlabor"
    assert result.interfaces, "mindestens eine Ethernet-Schnittstelle erwartet"
    assert all(i.name != "lo" for i in result.interfaces)


async def test_real_snmpd_wrong_credentials(snmpd: int) -> None:
    wrong_v3 = Credentials(
        "3",
        username="nexora",
        auth_protocol="SHA-256",
        auth_key="falschfalsch1",
        priv_protocol="AES",
        priv_key="privpass12345",
    )
    client = SnmpClient("127.0.0.1", snmpd, wrong_v3, timeout=1, retries=0, allow_loopback=True)
    try:
        with pytest.raises(SnmpError, match="abgelehnt"):
            await identify(client)
    finally:
        client.close()
    client = SnmpClient(
        "127.0.0.1",
        snmpd,
        Credentials("2c", community="falsch"),
        timeout=1,
        retries=0,
        allow_loopback=True,
    )
    try:
        with pytest.raises(SnmpError, match="Keine Antwort"):
            await identify(client)
    finally:
        client.close()


def test_snmp_test_cli(
    snmpd: int, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Diagnosebefehl: probiert v1 und v2c und zeigt die Originalmeldungen."""
    from nexora import cli

    config = tmp_path / "nexora.toml"
    config.write_text(
        'environment = "test"\n[database]\nurl = "postgresql+asyncpg://u:p@127.0.0.1/x"\n'
        '[logging]\nformat = "text"\n'
    )
    monkeypatch.setenv("NEXORA_CONFIG_FILE", str(config))
    monkeypatch.setenv("NEXORA_DISCOVERY__ALLOW_LOOPBACK", "true")
    monkeypatch.setenv("NEXORA_SNMP__TIMEOUT_SECONDS", "1")
    monkeypatch.setenv("NEXORA_SNMP__RETRIES", "0")
    assert (
        cli.main(["snmp-test", "127.0.0.1", "--port", str(snmpd), "--community", "geheim123"]) == 0
    )
    out = capsys.readouterr().out
    assert "SNMP v1: OK" in out and "SNMP v2c: OK" in out and "test-snmpd" in out
    assert cli.main(["snmp-test", "127.0.0.1", "--port", str(snmpd), "--community", "falsch"]) == 1
    out = capsys.readouterr().out
    assert "SNMP v1: FEHLER" in out and "Keine Version hat geantwortet" in out
    assert cli.main(["snmp-test", "127.0.0.1"]) == 1  # weder Profil noch Community
