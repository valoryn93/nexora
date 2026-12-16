# Nexora

Selbst gehostete Plattform, die das Homelab weitgehend automatisch dokumentiert
und in einer späteren Ausbaustufe Wartung und Updates steuert.

**Stand:** Version 0.3.1 – Phase 3 (Bestand und Job-Engine). Verfügbar sind
Anmeldung mit optionaler Zwei-Faktor-Anmeldung, Benutzer- und Rechteverwaltung,
Audit-Log, manuelle Pflege von Assets, Schnittstellen, IP-Adressen und Netzen mit
Änderungshistorie sowie die Job-Engine mit Worker-Dienst. Die automatische
Discovery folgt ab Phase 4.

## Installation (Debian 13, amd64)

Empfohlen ist ein unprivilegierter LXC mit 2 vCPU, 2 GB RAM und 16 GB Disk.

```bash
unzip nexora-0.3.1.zip
cd nexora-0.3.1
sudo ./install.sh
```

Das Skript fragt Hostname und IP-Adresse ab und schlägt passende Werte vor; Enter
übernimmt den Vorschlag. Bei einer Aktualisierung werden die bisherigen Werte
angeboten. Für automatisierte Läufe: `sudo ./install.sh --yes` (ohne
Rückfragen), optional mit `--hostname`, `--address` oder `--no-address`.

Danach ist Nexora unter `https://<hostname>/` erreichbar. Das Root-Zertifikat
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
| Logs | `journalctl -u nexora-api -u nexora-worker` |
| Worker neu starten | `systemctl restart nexora-worker` |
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
