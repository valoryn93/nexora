# Nexora

Selbst gehostete Plattform, die das Homelab weitgehend automatisch dokumentiert
und in einer späteren Ausbaustufe Wartung und Updates steuert.

**Stand:** Version 0.1.0 – Phase 1 (Grundgerüst). Funktional verfügbar sind
Installation, Health-Endpunkt und Statusseite. Dokumentations- und
Discovery-Funktionen folgen ab Phase 2.

## Installation (Debian 13, amd64)

Empfohlen ist ein unprivilegierter LXC mit 2 vCPU, 2 GB RAM und 16 GB Disk.

```bash
tar xzf nexora-0.1.0.tar.gz
cd nexora-0.1.0
sudo ./install.sh --hostname nexora.lan --address 192.168.10.40
```

Danach ist Nexora unter `https://nexora.lan/` erreichbar. Das Root-Zertifikat
der internen CA liegt unter `/etc/nexora/ca-root.crt` und muss auf den Geräten
als vertrauenswürdige Zertifizierungsstelle importiert werden.

Ein erneuter Aufruf von `install.sh` mit einem neueren Archiv aktualisiert die
Installation; Konfiguration und Daten bleiben erhalten.

## Betrieb

| Aufgabe | Befehl |
| --- | --- |
| Status | `sudo -u nexora-api /opt/nexora/current/venv/bin/nexora-manage status` |
| Konfiguration prüfen | `sudo -u nexora-api /opt/nexora/current/venv/bin/nexora-manage check-config` |
| Logs | `journalctl -u nexora-api` |
| Neustart | `systemctl restart nexora-api` |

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
