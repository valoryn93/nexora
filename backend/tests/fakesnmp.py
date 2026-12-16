"""Aufgezeichnete SNMP-Daten eines kleinen Switches (8 Ports, VLANs, LLDP, MAC-Tabelle)."""

from __future__ import annotations

from nexora.snmp import collector as c
from nexora.snmp.client import SnmpError, Value


def _mac_oid(mac: str) -> str:
    return ".".join(str(int(part, 16)) for part in mac.split(":"))


def switch_data() -> dict[str, Value]:
    data: dict[str, Value] = {
        c.SYS_DESCR: b"Managed Switch TL-SG2008 1.0",
        c.SYS_OBJECT_ID: "1.3.6.1.4.1.11863.1.1.1",
        c.SYS_UPTIME: 360000,
        c.SYS_CONTACT: b"admin",
        c.SYS_NAME: b"sw-keller",
        c.SYS_LOCATION: b"Keller\x00Rack",
    }
    for index in range(1, 9):
        data[f"{c.IF_DESCR}.{index}"] = f"gigabitEthernet 1/0/{index}".encode()
        data[f"{c.IF_NAME}.{index}"] = f"Gi1/0/{index}".encode()
        data[f"{c.IF_TYPE}.{index}"] = 6
        data[f"{c.IF_MTU}.{index}"] = 1500
        data[f"{c.IF_SPEED}.{index}"] = 1_000_000_000
        data[f"{c.IF_HIGH_SPEED}.{index}"] = 1000
        data[f"{c.IF_PHYS}.{index}"] = bytes([0x50, 0xD4, 0xF7, 0, 0, index])
        data[f"{c.IF_ADMIN}.{index}"] = 1
        data[f"{c.IF_OPER}.{index}"] = 1 if index <= 4 else 2
        data[f"{c.IF_ALIAS}.{index}"] = f"Port {index}".encode() if index == 1 else b""
        data[f"{c.BRIDGE_PORT_IFINDEX}.{index}"] = index
        data[f"{c.QPVID}.{index}"] = 10 if index != 1 else 1
    # Loopback und VLAN-Interface mit Management-IP
    data[f"{c.IF_DESCR}.100"] = b"lo"
    data[f"{c.IF_TYPE}.100"] = 24
    data[f"{c.IF_DESCR}.201"] = b"VLAN 1"
    data[f"{c.IF_NAME}.201"] = b"vlan1"
    data[f"{c.IF_TYPE}.201"] = 136
    data[f"{c.IP_AD_IFINDEX}.192.168.10.5"] = 201
    data[f"{c.IP_AD_MASK}.192.168.10.5"] = "255.255.255.0"
    data[f"{c.IP_AD_IFINDEX}.127.0.0.1"] = 100
    data[f"{c.QVLAN_NAME}.1"] = b"default"
    data[f"{c.QVLAN_NAME}.10"] = b"Server"
    data[f"{c.QVLAN_FDB_ID}.0.10"] = 10
    data[f"{c.QVLAN_FDB_ID}.0.1"] = 1
    # LLDP: an Port 1 hängt der Proxmox-Host (Chassis-MAC, Port enp1s0, mit Management-IP)
    data[f"{c.LLDP_LOC_PORT}.3.1"] = b"Gi1/0/1"
    data[f"{c.LLDP_LOC_PORT}.4.1"] = b"gigabitEthernet 1/0/1"
    data[f"{c.LLDP_REM}.4.0.1.1"] = 4
    data[f"{c.LLDP_REM}.5.0.1.1"] = bytes([0xBC, 0x24, 0x11, 0xAA, 0, 1])
    data[f"{c.LLDP_REM}.6.0.1.1"] = 5
    data[f"{c.LLDP_REM}.7.0.1.1"] = b"enp1s0"
    data[f"{c.LLDP_REM}.9.0.1.1"] = b"pve1"
    data[f"{c.LLDP_REM}.10.0.1.1"] = b"Debian GNU/Linux 13"
    data[f"{c.LLDP_REM_MAN}.3.0.1.1.1.4.192.168.10.2"] = 2
    # Zweiter LLDP-Nachbar an Port 2: unbekannter Access Point
    data[f"{c.LLDP_REM}.4.0.2.1"] = 4
    data[f"{c.LLDP_REM}.5.0.2.1"] = bytes([0x74, 0x83, 0xC2, 0, 0, 9])
    data[f"{c.LLDP_REM}.6.0.2.1"] = 7
    data[f"{c.LLDP_REM}.7.0.2.1"] = b"eth0"
    data[f"{c.LLDP_REM}.9.0.2.1"] = b"ap-flur"
    data[f"{c.LLDP_REM_MAN}.3.0.2.1.1.4.192.168.10.6"] = 2
    # MAC-Tabelle: Port 3 ein Server, Port 1 (LLDP-Uplink) viele Geräte, eigene MAC (self)
    fdb = [(10, "bc:24:11:00:02:01", 3, 3)]
    fdb += [(10, f"bc:24:11:00:10:{i:02x}", 1, 3) for i in range(15)]
    fdb += [(1, "50:d4:f7:00:00:01", 1, 4)]
    fdb += [(10, "aa:bb:cc:00:00:04", 4, 3)]
    for vlan, mac, port, status in fdb:
        data[f"{c.QFDB_PORT}.{vlan}.{_mac_oid(mac)}"] = port
        data[f"{c.QFDB_STATUS}.{vlan}.{_mac_oid(mac)}"] = status
    return data


def _oid_key(oid: str) -> tuple[int, ...]:
    return tuple(int(p) for p in oid.split("."))


class FakeWalker:
    """Beantwortet GET und WALK aus einem Wörterbuch; optional fehlerhafte Zweige."""

    def __init__(self, data: dict[str, Value], fail: set[str] | None = None) -> None:
        self.data = data
        self.fail = fail or set()
        self.walked: list[str] = []

    async def get(self, oids: list[str]) -> dict[str, Value]:
        return {oid: self.data.get(oid) for oid in oids}

    async def walk(self, oid: str) -> list[tuple[str, Value]]:
        self.walked.append(oid)
        if oid in self.fail:
            raise SnmpError("Keine Antwort per SNMP")
        prefix = oid + "."
        rows = [(k, v) for k, v in self.data.items() if k.startswith(prefix)]
        return sorted(rows, key=lambda r: _oid_key(r[0]))
