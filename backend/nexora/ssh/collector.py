"""Liest ein Debian-System über das Lesekonto aus (nur feste, lesende Befehle)."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from nexora.discovery.model import ObservedInterface
from nexora.ssh import parse
from nexora.ssh.client import SshSession

Log = Callable[[str, str], Awaitable[None]]

CMD_OS = "cat /etc/os-release"
CMD_KERNEL = "uname -r"
CMD_HOSTNAME = "hostname -f 2>/dev/null || hostname"
CMD_MEMINFO = "cat /proc/meminfo"
CMD_CPUS = "nproc"
CMD_DPKG = "dpkg-query -W -f='${Package}\\t${Version}\\t${Architecture}\\t${db:Status-Abbrev}\\n'"
CMD_APT = "apt list --upgradable 2>/dev/null"
CMD_UNITS = "systemctl list-units --type=service --all --no-legend --no-pager --plain"
CMD_UNIT_FILES = "systemctl list-unit-files --type=service --no-legend --no-pager"
CMD_IP = "ip -j addr show"
CMD_ROUTE = "ip -j route show default"
CMD_RESOLV = "cat /etc/resolv.conf"
CMD_RESOLVED = "cat /run/systemd/resolve/resolv.conf"
CMD_SS = "ss -H -tuln"
CMD_HELPER = "sudo -n /usr/local/sbin/nexora-helper inventory"


@dataclass
class SshResult:
    facts: dict[str, Any] = field(default_factory=dict)
    hostname: str | None = None
    interfaces: list[ObservedInterface] = field(default_factory=list)
    packages: dict[tuple[str, str], parse.Package] | None = None
    complete: bool = True
    warnings: list[str] = field(default_factory=list)


class SshCollector:
    def __init__(self, session: SshSession, log: Log) -> None:
        self.session = session
        self.log = log
        self.result = SshResult()

    async def _warn(self, message: str, *, partial: bool) -> None:
        if partial:
            self.result.complete = False
        self.result.warnings.append(message)
        await self.log(message, "warning")

    async def _out(self, command: str, *, partial: bool, label: str) -> str | None:
        done = await self.session.run(command)
        if done.exit_status != 0:
            detail = done.stderr.strip().splitlines()[-1][:200] if done.stderr.strip() else ""
            await self._warn(
                f"{label} nicht lesbar (Exit {done.exit_status}) {detail}".strip(), partial=partial
            )
            return None
        return done.stdout

    async def collect(self) -> SshResult:
        facts = self.result.facts
        os_text = await self._out(CMD_OS, partial=True, label="Betriebssystem")
        release = parse.os_release(os_text or "")
        facts.update(
            {
                "system.os_id": release.get("ID"),
                "system.os_name": release.get("PRETTY_NAME"),
                "system.os_version": release.get("VERSION_ID"),
                "system.os_codename": release.get("VERSION_CODENAME"),
            }
        )
        kernel = await self._out(CMD_KERNEL, partial=True, label="Kernel")
        facts["system.kernel"] = (kernel or "").strip()[:100] or None
        hostname = (await self._out(CMD_HOSTNAME, partial=False, label="Hostname") or "").strip()
        if hostname and len(hostname) <= 253:
            self.result.hostname = hostname.lower().rstrip(".")
            facts["system.hostname"] = self.result.hostname
        cpus = (await self._out(CMD_CPUS, partial=False, label="CPU") or "").strip()
        facts["system.cpu_count"] = int(cpus) if cpus.isdigit() else None
        facts["system.memory_bytes"] = parse.meminfo_total(
            await self._out(CMD_MEMINFO, partial=False, label="Arbeitsspeicher") or ""
        )

        await self._packages(release)
        await self._services()
        await self._network()
        await self._helper()
        self.result.facts = {k: v for k, v in facts.items() if v is not None}
        return self.result

    async def _packages(self, release: dict[str, str]) -> None:
        debian_like = "debian" in (release.get("ID", "") + " " + release.get("ID_LIKE", ""))
        done = await self.session.run(CMD_DPKG)
        if done.exit_status != 0:
            await self._warn("Paketliste nicht lesbar (kein dpkg?).", partial=debian_like)
            return
        packages = parse.dpkg_packages(done.stdout)
        apt = await self.session.run(CMD_APT)
        if apt.exit_status == 0:
            parse.merge_upgrades(packages, parse.apt_upgradable(apt.stdout))
        else:
            await self._warn("Verfügbare Updates nicht lesbar (apt).", partial=False)
        self.result.packages = packages
        upgradable = [p for p in packages.values() if p.upgradable_to]
        self.result.facts.update(
            {
                "system.packages_count": len(packages),
                "system.upgradable_count": len(upgradable),
                "system.security_updates": sum(
                    1 for p in upgradable if parse.is_security_origin(p.upgrade_origin)
                ),
            }
        )

    async def _services(self) -> None:
        units = await self._out(CMD_UNITS, partial=False, label="Dienste")
        files = await self._out(CMD_UNIT_FILES, partial=False, label="Dienst-Autostart")
        if units is None:
            return
        services = parse.services(units, files or "")
        self.result.facts["system.services"] = services
        self.result.facts["system.failed_services"] = sum(
            1 for s in services if s["active"] == "failed"
        )

    async def _network(self) -> None:
        addr = await self._out(CMD_IP, partial=False, label="Netzwerk")
        for entry in parse.ip_interfaces(addr or ""):
            self.result.interfaces.append(
                ObservedInterface(
                    name=entry["name"],
                    mac=entry["mac"],
                    mtu=entry["mtu"],
                    addresses=entry["addresses"],
                )
            )
        route = await self._out(CMD_ROUTE, partial=False, label="Standardroute")
        self.result.facts["network.gateway"] = parse.default_gateway(route or "")
        resolv = await self._out(CMD_RESOLV, partial=False, label="DNS-Konfiguration")
        servers = parse.resolv_nameservers(resolv or "")
        if servers and all(s.startswith("127.") for s in servers):
            # systemd-resolved: die echten Server stehen in der Datei des Dienstes
            upstream = await self.session.run(CMD_RESOLVED)
            if upstream.exit_status == 0:
                servers = parse.resolv_nameservers(upstream.stdout) or servers
        self.result.facts["network.dns"] = servers or None

    async def _helper(self) -> None:
        done = await self.session.run(CMD_HELPER)
        output = parse.helper_output(done.stdout) if done.exit_status == 0 else None
        if output is None or not output.ok:
            self.result.facts["system.helper"] = "missing"
            await self._warn(
                "nexora-helper nicht verfügbar (Setup-Skript ausführen, sudo installieren); "
                "Ports ohne Prozesse, keine Docker-Daten.",
                partial=False,
            )
            ss = await self._out(CMD_SS, partial=False, label="Ports")
            self.result.facts["system.ports"] = parse.listening_ports(ss or "")
            return
        self.result.facts["system.helper"] = "ok"
        self.result.facts["system.ports"] = output.ports
        if output.docker_available:
            if output.docker_error:
                await self._warn("Docker-Container nicht lesbar.", partial=False)
            self.result.facts["docker.containers"] = output.containers
            self.result.facts["docker.compose_projects"] = sorted(
                {c["compose_project"] for c in output.containers if c["compose_project"]}
            )
