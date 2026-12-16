# Nexora

Selbst gehostete Plattform, die das Homelab weitgehend automatisch dokumentiert
und in einer späteren Ausbaustufe Wartung und Updates steuert.

**Stand:** Version 0.6.1 – Phase 6 (OPNsense, SNMP/LLDP, Netzwerk-Clients).
Verfügbar sind Anmeldung mit optionaler Zwei-Faktor-Anmeldung, Benutzer- und
Rechteverwaltung, Audit-Log, Assets, Schnittstellen, IP-Adressen und Netze mit
Änderungshistorie, die Job-Engine mit Worker-Dienst sowie die automatische
Erfassung von Proxmox-Knoten, VMs, Containern und dem Sicherungsstand aus dem PBS
sowie Pakete, Updates, Dienste, Ports und Docker-Container per SSH, Netzwerkgeräte
per SNMP mit LLDP und MAC-Tabellen und Netze, DHCP-Leases und ARP aus der OPNsense.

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

Danach ist Nexora unter `https://<hostname>/` erreichbar. Das Root-Zertifikat
der internen CA liegt unter `/etc/nexora/ca-root.crt` und muss auf den Geräten
als vertrauenswürdige Zertifizierungsstelle importiert werden.

Beim ersten Lauf legt der Installer den Administrator `admin` an und gibt das
Startpasswort einmalig aus; es muss bei der ersten Anmeldung geändert werden.

Ein erneuter Aufruf von `install.sh` mit einem neueren Archiv aktualisiert die
Installation; Konfiguration, Daten und Benutzer bleiben erhalten.

## Discovery einrichten (Proxmox VE und PBS)

1. Unter **Discovery → Quelle hinzufügen** Art und Adresse eintragen
   (z. B. `https://192.168.10.2:8006`) und **Zertifikat prüfen** wählen.
2. Den angezeigten SHA-256-Fingerabdruck mit dem Wert auf dem Server vergleichen
   und bestätigen.
3. Auf dem Server ein reines Lese-Token anlegen. Die Befehle zeigt das Formular
   unter „So legen Sie das Token an“:
   - Proxmox VE: Benutzer `nexora@pve`, Rolle `PVEAuditor`, Token `discovery`
     mit Privilege Separation.
   - PBS: Benutzer `nexora@pbs`, Rolle `Audit`, Token `discovery`.
4. Token-ID und Geheimnis eintragen, Intervall wählen (0 = nur manuell), speichern.
5. Neue Funde erscheinen unter **Discovery → Freigabeliste**: übernehmen, einem
   vorhandenen Asset zuordnen oder ignorieren.

Für IP-Adressen von VMs braucht das Token zusätzlich das Recht
`VM.GuestAgent.Audit` (PVE 9) bzw. `VM.Monitor` (PVE 8), und in der VM muss der
QEMU-Gast-Agent laufen. Ändert sich das Zertifikat eines Servers, stoppt die
Abfrage, ohne das Token zu senden. Dann in der Quelle das Zertifikat neu prüfen
und bestätigen.

## SSH-Discovery einrichten (Debian-Systeme)

1. Unter **SSH** den Schlüssel von Nexora erzeugen.
2. Das **Setup-Skript** herunterladen und auf jedem Zielsystem einmal als root
   ausführen (`sh nexora-setup.sh`). Es legt das Konto `nexora-ro` an, das sich
   nur mit dem Schlüssel von Nexora und nur von dessen Adresse anmelden darf,
   installiert `/usr/local/sbin/nexora-helper` und erlaubt per sudo nur
   `nexora-helper inventory`. Für Ports mit Prozessen und Docker-Daten muss
   `sudo` installiert sein. Entfernen: `sh nexora-setup.sh --remove`.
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
