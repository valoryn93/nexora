# Nexora

Selbst gehostete Plattform, die das Homelab weitgehend automatisch dokumentiert
und in einer späteren Ausbaustufe Wartung und Updates steuert.

**Stand:** Version 0.2.0 – Phase 2 (Anmeldung und Verwaltung). Verfügbar sind
Installation, Anmeldung mit optionaler Zwei-Faktor-Anmeldung, Benutzer- und
Rechteverwaltung, Audit-Log und Statusseite. Dokumentations- und
Discovery-Funktionen folgen ab Phase 3.

## Installation (Debian 13, amd64)

Empfohlen ist ein unprivilegierter LXC mit 2 vCPU, 2 GB RAM und 16 GB Disk.

```bash
unzip nexora-0.2.0.zip
cd nexora-0.2.0
sudo ./install.sh --hostname nexora.lan --address 192.168.10.40
```

Danach ist Nexora unter `https://nexora.lan/` erreichbar. Das Root-Zertifikat
der internen CA liegt unter `/etc/nexora/ca-root.crt` und muss auf den Geräten
als vertrauenswürdige Zertifizierungsstelle importiert werden.

Beim ersten Lauf legt der Installer den Administrator `admin` an und gibt das
Startpasswort einmalig aus; es muss bei der ersten Anmeldung geändert werden.

Ein erneuter Aufruf von `install.sh` mit einem neueren Archiv aktualisiert die
Installation; Konfiguration, Daten und Benutzer bleiben erhalten.

**Master-Schlüssel sichern:** `/etc/nexora/secrets/master.key` verschlüsselt
gespeicherte Geheimnisse (z. B. Zwei-Faktor-Schlüssel). Bitte getrennt von
Datenbank-Backups aufbewahren.

## Betrieb

| Aufgabe | Befehl |
| --- | --- |
| Status | `sudo -u nexora-api /opt/nexora/current/venv/bin/nexora-manage status` |
| Konfiguration prüfen | `sudo -u nexora-api /opt/nexora/current/venv/bin/nexora-manage check-config` |
| Logs | `journalctl -u nexora-api` |
| Neustart | `systemctl restart nexora-api` |
| Notfallzugang | `sudo -u nexora-api /opt/nexora/current/venv/bin/nexora-manage reset-password admin --disable-totp` |

Konfiguration: `/etc/nexora/nexora.toml` (enthält keine Geheimnisse).

## Entwicklung

```bash
# Backend (PostgreSQL muss laufen; Test-DSN über NEXORA_TEST_ADMIN_DSN)
cd backend && uv sync && uv run pytest
# Frontend
cd frontend && npm ci && npm run dev
# Release-Archiv
./deploy/build-release.sh
```
