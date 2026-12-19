# Nexora

Selbst gehostete Plattform, die das Homelab weitgehend automatisch dokumentiert
und in einer späteren Ausbaustufe Wartung und Updates steuert.

**Stand:** Version 1.1.0 – Dokumentationsplattform mit Updates per Klick aus GitHub-Releases.
Nexora erfasst Proxmox VE, PBS, OPNsense, Home Assistant, Debian-Systeme (SSH) und
Netzwerkgeräte (SNMP, LLDP, MAC-Tabellen), scannt private Netze, zeichnet die
Topologie, führt Dokumentation, Dienste und Zugänge (Passwörter verschlüsselt) je Asset,
weist auf Risiken hin (Sicherungen, Updates, Dienste) und erzeugt PDF-Berichte.
Die vollständige Dokumentation liegt als PDF unter `docs/Nexora-Dokumentation.pdf`.

## Installation (Debian 13, amd64)

Empfohlen ist ein unprivilegierter LXC mit 2 vCPU, 2 GB RAM und 16 GB Disk.

```bash
unzip nexora-0.6.1.zip
cd nexora-0.6.1
sudo ./install.sh
```

Das Skript fragt Hostname und IP-Adresse ab und schlägt passende Werte vor; Enter
übernimmt den Vorschlag. Bei einer Aktualisierung werden die bisherigen Werte
angeboten. Für automatisierte Läufe: `sudo ./install.sh --yes` (ohne
Rückfragen), optional mit `--hostname`, `--address` oder `--no-address`.

### Blanko-Installation mit einem Befehl

In einem frischen Debian-13-LXC (als root) lädt `deploy/get-nexora.sh` das neueste
Release, prüft die SHA-256-Prüfsumme, schlägt Hostname samt DNS-Suffix und
IP-Adresse des Containers vor (Enter übernimmt) und startet `install.sh`, das die
Werte vor der Installation noch einmal bestätigen lässt.

```bash
# Öffentliches Repository
curl -fsSL https://raw.githubusercontent.com/valoryn93/nexora/main/deploy/get-nexora.sh | bash

# Privates Repository: Fine-grained Token (nur dieses Repo, "Contents: Read-only")
export NEXORA_GITHUB_TOKEN='<token>'
curl -fsSL -H "Authorization: Bearer ${NEXORA_GITHUB_TOKEN}" \
  https://raw.githubusercontent.com/valoryn93/nexora/main/deploy/get-nexora.sh | bash
```

Optionale Variablen: `NEXORA_VERSION` (z. B. `1.2.0`), `NEXORA_HOSTNAME`,
`NEXORA_ADDRESS`. Weitere Argumente gehen an `install.sh`. Ohne Terminal läuft die
Installation mit den erkannten bzw. vorgegebenen Werten ohne Rückfragen.

Danach ist Nexora unter `https://<hostname>/` erreichbar. Das Root-Zertifikat
der internen CA liegt unter `/etc/nexora/ca-root.crt` und muss auf den Geräten
als vertrauenswürdige Zertifizierungsstelle importiert werden.

Beim ersten Lauf legt der Installer den Administrator `admin` an und gibt das
Startpasswort einmalig aus; es muss bei der ersten Anmeldung geändert werden.

Ein erneuter Aufruf von `install.sh` mit einem neueren Archiv aktualisiert die
Installation; Konfiguration, Daten und Benutzer bleiben erhalten.

## Discovery einrichten (Proxmox VE und PBS)

Der Assistent unter **Discovery › Quellen › Quelle hinzufügen** führt in vier Schritten:

1. **Art und Adresse** eintragen (z. B. `https://192.168.10.2:8006`), „Weiter“ liest das
   Zertifikat aus.
2. **Zertifikat**: den SHA-256-Fingerabdruck mit dem Wert auf dem Server vergleichen und
   bestätigen.
3. **Token**: auf dem Server ein reines Lese-Token anlegen (die Befehle stehen im Schritt):
   - Proxmox VE: Benutzer `nexora@pve`, Rolle `PVEAuditor`, Token `discovery`
     mit Privilege Separation.
   - PBS: Benutzer `nexora@pbs`, Rolle `Audit`, Token `discovery`.
4. **Prüfen und anlegen**: Intervall wählen (0 = nur manuell); „Anlegen und abfragen“
   startet die erste Abfrage sofort.

Neue Funde erscheinen unter **Discovery › Freigabe**. Eindeutige Funde sind vorausgewählt
und lassen sich mit „Alle eindeutigen übernehmen“ in einem Schritt anlegen; Funde, die einem
vorhandenen Asset ähneln, stehen unter „Bitte prüfen“ mit dem Vorschlag zum Zuordnen.

Für IP-Adressen von VMs braucht das Token zusätzlich das Recht
`VM.GuestAgent.Audit` (PVE 9) bzw. `VM.Monitor` (PVE 8), und in der VM muss der
QEMU-Gast-Agent laufen. Ändert sich das Zertifikat eines Servers, stoppt die
Abfrage, ohne das Token zu senden. Dann in der Quelle das Zertifikat neu prüfen
und bestätigen.

## SSH-Discovery einrichten (Debian-Systeme)

1. Unter **SSH** den Schlüssel von Nexora erzeugen.
2. Den **Befehl für das Zielsystem** (unter SSH, „Befehl kopieren“) auf jedem Zielsystem
   als root einfügen. Er lädt das Setup-Skript von Nexora, prüft es gegen den im Befehl
   stehenden SHA-256-Wert (das Zertifikat der internen CA wird dafür nicht geprüft,
   `curl -k`) und startet es. Das Skript zeigt, was es einrichtet, und fragt mit Ja/Nein
   nach. Es legt das Konto `nexora-ro` an, das sich nur mit dem Schlüssel von Nexora und
   nur von dessen Adresse anmelden darf, installiert `/usr/local/sbin/nexora-helper` und
   erlaubt per sudo nur `nexora-helper inventory`. Fehlt `sudo`, installiert es das Skript
   mit apt-get (für Ports mit Prozessen und Docker-Daten nötig). Das Zielsystem braucht
   `curl`. Alternativ das Skript herunterladen und mit `sh nexora-setup.sh` (`--yes` ohne
   Rückfrage) ausführen; entfernen: `sh nexora-setup.sh --remove`.
3. Unter **SSH → Ziele** die Systeme auswählen und einschalten. Adresse ist die
   primäre IP; abweichend lässt sie sich am Asset im Reiter „System“ setzen.
4. **Abfragen**: Beim ersten Kontakt zeigt Nexora den Hostkey. Mit der Ausgabe
   des Setup-Skripts vergleichen und bestätigen, danach erneut abfragen.

## OPNsense anbinden

1. In der OPNsense unter *System → Zugang → Benutzer* einen Benutzer `nexora`
   anlegen und nur lesende Rechte vergeben: Schnittstellenübersicht,
   ARP-Tabelle, DHCP-Leases des verwendeten Dienstes und optional Firmware
   (für die Versionsanzeige). Beim Benutzer einen API-Schlüssel erzeugen.
2. In Nexora unter **Discovery → Quelle hinzufügen** die Art *OPNsense* wählen,
   Adresse eintragen, Zertifikat prüfen und bestätigen, API-Key und -Secret
   eintragen.
3. Nach der ersten Abfrage: fehlende Netze sind angelegt, die Firewall steht in
   der Freigabeliste, unbekannte Geräte unter **Clients**.

## SNMP einrichten

1. Unter **SNMP** ein Profil anlegen (empfohlen v3 mit SHA-256 und AES).
2. **Gerät hinzufügen**: IP-Adresse, Profil, *Abfragen*, Name und Typ prüfen,
   *Hinzufügen und abfragen*. Vorhandene Assets lassen sich in der Liste per
   Mehrfachauswahl mit einem Profil einschalten.
3. LLDP-Nachbarn, die noch kein Asset sind, schlägt Nexora unter *Per LLDP
   entdeckt* zum Hinzufügen vor.

**Wenn ein Gerät nicht antwortet:** SNMP-Geräte schweigen bei jedem Fehler.
Version und Verfahren müssen exakt zu den Einstellungen am Gerät passen (viele
Drucker können nur v1, viele Geräte kein SHA-256). Im Nexora-LXC prüfen:

    sudo nexora-manage snmp-test 192.168.10.50 --community public
    sudo nexora-manage snmp-test 192.168.10.50 --profile "Switches v3"

Antwortet keine Version, liegt es am Netz oder am Gerät: SNMP aktiv?
Zugriffsliste am Gerät mit der Adresse von Nexora? Firewall-Regel für UDP 161
vom Nexora-LXC zum Gerät?

**Master-Schlüssel sichern:** `/etc/nexora/secrets/master.key` verschlüsselt
gespeicherte Geheimnisse (z. B. Zwei-Faktor-Schlüssel). Bitte getrennt von
Datenbank-Backups aufbewahren.

## Home Assistant anbinden

In Home Assistant unter Profil › Sicherheit ein „Langlebiges Zugangstoken“ erzeugen
(für Bereiche und Geräte von einem Administrator). In Nexora unter Discovery › Quellen
eine Quelle „Home Assistant“ mit `https://ha.lan:8123` oder `http://…` anlegen. Bei HTTP
wird das Token unverschlüsselt übertragen; Nexora warnt entsprechend.

## Netzwerkscan, Topologie, Berichte

- **Suche**: `/` drücken und Name, IP-Adresse, Dienst, Zugang oder Eintrag tippen.
- **Scan** (Discovery › Quellen › Netzwerkscan): private Netze bis /22, TCP-Verbindungsaufbau
  auf typische Ports; danach zeigt Nexora die gefundenen Geräte unter Clients, neue
  hervorgehoben. Ein Scan kann von IDS als Angriff gewertet werden.
- **Topologie** (Inventar › Topologie): Karte aus Proxmox, LLDP, MAC-Tabellen und manuellen
  Verbindungen; Klick auf einen Knoten zeigt Details, Export als PNG.
- **Berichte** (Verwaltung › Berichte): PDF-Gesamtbericht als Kurzfassung oder vollständig
  (vollständig auch wöchentlich automatisch), Vorschau im Browser, Bericht je Asset; Ablage `/var/lib/nexora/reports`, Aufbewahrung `[reports]` in der
  Konfiguration.

## Dokumentation, Standorte, Notfallexport

- **Standorte** (Inventar › Standorte): z. B. Wohnhaus und Ferienhaus; Assets, Netze und
  Einträge zuordnen und danach filtern.
- **Netze** mit DNS-Suffix, DHCP-Bereich (Kurzform `192.168.20.10-199`), IPv6-Präfix und
  Netzart; **Assets** mit Funktion; **Zugänge** mit Kategorie und weiteren Geheimnissen.
- **Dokumentation** (Dokumentation › Einträge): alles, was kein Gerät ist – Internetzugang,
  WLAN (mit QR-Code zum Verbinden), E-Mail und Provider, Lizenzen, USV, Sicherungskonzept,
  Software-Anleitungen, Konten, wichtige Hinweise. Geheimnisfelder werden verschlüsselt
  gespeichert und nur mit dem Recht „Passwörter abrufen“ in die Zwischenablage kopiert.
  Vorlagen lassen sich unter Dokumentation › Vorlagen anpassen oder neu anlegen.
- **Wichtig** angeheftete Einträge stehen oben in der Übersicht; Datumsfelder mit
  Ablaufwarnung melden sich 30 Tage vorher.
- **Notfallexport** (Verwaltung › Berichte): alle Angaben samt Passwörtern als PDF und JSON
  in einem 7z-Archiv mit AES-256 (auch die Dateinamen). Offline aufbewahren, Passphrase
  getrennt davon. Öffnen mit 7-Zip, NanaZip, Keka oder `7z x`.

## Sicherung, Wiederherstellung, Aktualisierung

| Aufgabe | Befehl |
| --- | --- |
| Sicherung | `sudo nexora-backup` (Ziel `/var/backups/nexora`, `--with-reports`, `--keep N`) |
| Master-Schlüssel exportieren | `sudo nexora-backup --export-key /root/nexora-master.key` |
| Tägliche Sicherung | `sudo systemctl enable --now nexora-backup.timer` |
| Wiederherstellen | `sudo nexora-restore /var/backups/nexora/nexora-backup-….tar.gz [--key DATEI]` |
| Schlüssel prüfen | `sudo nexora-manage check-secrets` |
| Aktualisieren | Verwaltung › System › Updates (ab 1.1.0) oder Release entpacken und `sudo ./update.sh` |

### Updates per Klick

Nexora prüft täglich die Releases im Repository aus `[update] repository` in
`/etc/nexora/nexora.toml` und zeigt neue Versionen in der Übersicht. Admins installieren
unter **Verwaltung › System › Updates**. Ein eigener Root-Dienst (`nexora-update.service`)
lädt das Paket, prüft alle Prüfsummen und startet `update.sh` mit Sicherung und Rücksprung.

- Privates Repository: unter Verwaltung › System einen Fine-grained Token hinterlegen –
  nur für dieses Repository, Berechtigung „Contents: Read-only“.
- Release veröffentlichen: Version in `backend/pyproject.toml` und
  `frontend/package.json` erhöhen, `CHANGELOG.md` ergänzen, auf GitHub ein Release mit Tag
  `vX.Y.Z` veröffentlichen. Der Workflow „Release“ hängt `nexora-X.Y.Z.tar.gz` und die
  Prüfsumme an; erst dann ist die Version installierbar.
- Von 1.0.0 auf 1.1.0 einmalig von Hand (`sudo ./update.sh`), weil 1.0.0 die Funktion
  noch nicht kennt.
- Protokoll: Oberfläche, `/var/lib/nexora-update/update.log`, `journalctl -u nexora-update`.

Der Master-Schlüssel ist nie im Sicherungsarchiv. Ohne ihn sind gespeicherte Tokens,
SSH-Schlüssel und Zwei-Faktor-Geheimnisse nach einer Wiederherstellung unlesbar.

## Betrieb

| Aufgabe | Befehl |
| --- | --- |
| Status | `sudo nexora-manage status` |
| Konfiguration prüfen | `sudo nexora-manage check-config` |
| Logs | `journalctl -u nexora-api -u nexora-worker` |
| Worker neu starten | `systemctl restart nexora-worker` |
| Neustart | `systemctl restart nexora-api` |
| Notfallzugang | `sudo nexora-manage reset-password <Benutzername> --disable-totp` (Standard `admin`) |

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

## Lizenz

GNU Affero General Public License v3.0, siehe `LICENSE`.
