# Changelog

Alle relevanten Änderungen an Nexora. Versionierung nach Semantic Versioning.

Version 1.2.4 – 19.12.2026
- Added: Setup für Zielsysteme mit einem Befehl: Unter SSH steht ein fertiger Befehl, den man als root auf dem Zielsystem einfügt. Er lädt das Skript von Nexora (Abruf nur mit einem Token, das aus Schlüssel und Quelladresse abgeleitet ist und beim Schlüsselwechsel verfällt), prüft es gegen den im Befehl stehenden SHA-256-Wert und startet es. API GET /ssh/setup.sh.
- Added: Das Setup-Skript zeigt vorab, was es einrichtet, und fragt mit Ja/Nein nach (Option --yes überspringt die Frage, ohne Terminal wird sonst nichts ausgeführt). Fehlt sudo, wird es mit apt-get installiert; das Skript weist vorher darauf hin.
- Added: Fehlgeschlagene und unterbrochene Jobs der letzten 24 Stunden erscheinen wieder in der Übersicht, jetzt mit Liste. Admins löschen Meldungen einzeln oder gesammelt (samt Protokoll, im Audit-Log). API GET /jobs/recent-failures, DELETE /jobs/{id}, POST /jobs/recent-failures/clear.
- Added: Passwörter und weitere Geheimnisse (Zugänge, Einträge) lassen sich mit dem Recht „Passwörter abrufen“ im Klartext anzeigen („Anzeigen“); der Wert verschwindet nach 30 Sekunden, beim Verlassen der Seite und über „Verbergen“. Jeder Abruf steht im Audit-Log.
- Added: Der WLAN-QR-Code lässt sich als SVG oder PNG herunterladen.
- Fixed: Der WLAN-QR-Code wurde nicht angezeigt, weil die Content-Security-Policy keine blob:-Adressen für Bilder erlaubt. Das Bild wird jetzt als data:-Adresse eingebunden; die CSP bleibt unverändert.

Version 1.2.3 – 19.12.2026
- Added: Sammeländerung auch in der Netzliste (nur Admins): Netze markieren und Standort, Netzart oder DNS-Suffix gemeinsam setzen oder leeren; ganz oder gar nicht, jede Änderung steht einzeln in der Historie. API POST /networks/bulk-update.
- Added: Benutzername (Anmeldename) und Anzeigename lassen sich unter Verwaltung › Benutzer ändern („Namen ändern“), auch beim Administrator und beim eigenen Konto. Ein vergebener Name wird abgelehnt, laufende Sitzungen bleiben gültig, das Audit-Log hält alten und neuen Namen fest.
- Changed: Drucker erscheinen in der Betriebssystem-Statistik und -Spalte nicht mehr als „Drucker-Firmware“, sondern ohne Angabe wie die übrigen Netzwerkgeräte.
- Removed: Hinweis „N Job(s) in den letzten 24 Stunden fehlgeschlagen“ aus der Übersicht; fehlgeschlagene Jobs bleiben unter Verwaltung › Jobs und im Systemstatus sichtbar.

Version 1.2.2 – 19.12.2026
- Added: Sammeländerung in der Assetliste (nur Admins): Assets per Kontrollkästchen markieren und „Verbunden mit“, „Läuft auf“, Standort oder Funktion gemeinsam setzen oder leeren. Die Änderung gilt ganz oder gar nicht, jedes Asset durchläuft dieselben Prüfungen wie die Einzeländerung (Ziel passt, kein Kreis), und die Historie jedes Assets hält sie einzeln fest. Zeigt das Ziel auf ein markiertes Asset, bleibt dieses dafür unverändert.
- Added: API POST /assets/bulk-update (höchstens 200 Assets je Aufruf).

Version 1.2.1 – 18.12.2026
- Fixed: Discovery der OPNsense brach vor Version 24.1 mit „Schnittstellen nicht lesbar“ ab, weil dort die Schnittstellen-Übersicht fehlt (HTTP 404). Nexora liest die Schnittstellen jetzt ersatzweise über die Diagnose-API; die Fehlermeldung unterscheidet fehlenden Endpunkt (404) und fehlendes Recht (403).
- Added: Bootstrap-Skript deploy/get-nexora.sh für die Blanko-Installation in einem frischen LXC mit einem Befehl: lädt das Release (auch aus privatem Repository mit Token), prüft die Prüfsumme, schlägt Hostname mit DNS-Suffix und IP-Adresse vor und startet install.sh.

Version 1.2.0 – 18.12.2026
- Added: Standorte (Inventar › Standorte) mit Adresse und Beschreibung; Assets, Netze und Einträge lassen sich einem Standort zuordnen und danach filtern.
- Added: Netze mit DNS-Suffix, DHCP-Bereich (Kurzform „192.168.20.10-199“ wird ergänzt und gegen das Netz geprüft), IPv6-Präfix, Netzart (Management, Server, Clients, IoT, DMZ, Gast, VPN, WAN) und Standort; Anzeige DNS-Server 1 und 2 getrennt.
- Added: Assets mit Feld „Funktion“ (z. B. „PiHole Gastnetz“, durchsuchbar) und Standort; „Ort“ beschreibt die Stelle innerhalb des Standorts.
- Added: Gerätetyp USV (eigenes Symbol in der Topologie, nur bei „Verbunden mit“ wählbar).
- Added: Zugänge mit Kategorie (Administrator, Dienstkonto, Gerät, Webportal, Anbieter, Sonstiges) und beliebig vielen weiteren Geheimnissen je Zugang (PIN, Wiederherstellungsschlüssel …), verschlüsselt wie das Passwort; Kopieren eines Zugangs nimmt sie mit.
- Added: Dokumentation mit frei definierbaren Vorlagen (wie die Flexible Assets von IT Glue): Feldtypen Text, Markdown, Zahl, Datum, Auswahl, URL, Ja/Nein, Verweise auf Assets, Netze, Standorte und Zugänge sowie verschlüsselte Geheimnisfelder. Verwaltung › Vorlagen zum Anpassen und Anlegen.
- Added: Mitgelieferte Vorlagen Wichtige Hinweise, Internetzugang, WLAN, E-Mail und Provider, Lizenz, USV, Sicherungskonzept, Software-Anleitung und Konto (Kontotyp Microsoft-Konto, Google-Konto, Apple-ID, E-Mail-Postfach, Lokales Konto, Sonstiges).
- Added: Einträge als „Wichtig“ anheften; sie erscheinen oben in der Übersicht und im Bericht im Kapitel „Wichtig“.
- Added: Ablaufwarnungen für Datumsfelder (z. B. Vertragsende, Lizenzablauf, Batteriewechsel, Wiederherstellungstest) 30 Tage vorher und bei Überschreitung in den Hinweisen der Übersicht.
- Added: QR-Code zum Verbinden mit einem WLAN (enthält das Kennwort; nur mit dem Recht „Passwörter abrufen“, im Audit-Log).
- Added: Verknüpfte Dokumentation im Reiter „Dokumentation“ eines Assets; globale Suche findet Einträge und Standorte.
- Added: Notfallexport (Verwaltung › Berichte): Gesamtdokumentation mit allen Passwörtern und Geheimnissen als PDF und JSON in einem 7z-Archiv, AES-256-verschlüsselt einschließlich der Dateinamen; öffnbar mit 7-Zip, NanaZip, Keka und p7zip.
- Changed: PDF-Bericht mit Standorten, Netzsteckbriefen (DNS-Suffix, DHCP-Bereich, IPv6), Funktion je Asset, Kapitel „Wichtig“ und „Dokumentation“; Geheimnisfelder erscheinen nur als „hinterlegt“.
- Security: Geheimnisfelder und weitere Geheimnisse liegen nie in den Feldwerten, sondern einzeln AES-256-GCM-verschlüsselt im Secret-Speicher; Abruf nur mit dem Recht „Passwörter abrufen“, jeder Abruf im Audit-Log (ohne Wert). Text- und Markdown-Felder lehnen offensichtliche Klartextpasswörter ab.
- Security: Notfallexport nur für Administratoren mit dem Recht „Passwörter abrufen“ und erneuter Eingabe des Anmeldepassworts; Passphrase mit Passwortrichtlinie (mindestens 12 Zeichen, nicht das Anmeldepasswort); Klartext entsteht nur im Arbeitsspeicher; Erfolg und Ablehnung stehen im Audit-Log.

Version 1.1.1 – 18.12.2026
- Fixed: Installation von 1.1.0 scheiterte mit „No module named 'httpx'“: die Bibliothek für die Update-Funktion war nur als Entwicklungsabhängigkeit eingetragen und fehlte im Paket. Jetzt Laufzeitabhängigkeit.
- Added: Der Paketbau installiert das Paket probeweise offline aus den mitgelieferten Wheels in eine leere Umgebung und importiert jedes Modul; fehlt eine Abhängigkeit, bricht der Bau ab.

Version 1.1.0 – 18.12.2026
- Added: Update-Funktion unter Verwaltung › System: tägliche und manuelle Prüfung auf neue Releases im GitHub-Repository, Versionshinweise, Installation mit einem Klick (nur Admins); Hinweis auf neue Versionen in der Übersicht.
- Added: Root-Updater nexora-update.service mit nexora-update.path; lädt das Release selbst, prüft Prüfsummen und Archivinhalt und startet update.sh (Sicherung vorher, automatischer Rücksprung bei Fehlern). Status und Protokoll in der Oberfläche.
- Added: GitHub-Workflow „Release“, der beim Veröffentlichen eines Releases das Installationspaket mit Prüfsumme anhängt.
- Added: Feld „Verbunden mit“ (Netzanbindung, z. B. LXC hinter einer OPNsense) neben „Läuft auf“ (Host); Liste, Asset-Detail („Läuft hier“, „Hier angebunden“), Topologie und PDF-Bericht zeigen beides.
- Added: Befehle nexora-manage self-update und update-token (intern für den Updater); Abschnitt [update] in nexora.toml.
- Changed: „Läuft auf“ nimmt nur noch Geräte an, auf denen etwas laufen kann; Firewalls, Router, Switches, Access Points, Drucker, IoT-Geräte und Clients sind nur bei „Verbunden mit“ wählbar. Bestehende Zuordnungen auf solche Geräte werden bei der Migration nach „Verbunden mit“ verschoben.
- Changed: Netzwerkgeräte ohne erfasstes Betriebssystem bekommen keine Betriebssystem-Angabe mehr; „Netzwerk-Firmware“ entfällt in Übersicht, Assetliste und Bericht.
- Changed: Lizenzangabe in den Paketen auf AGPL-3.0 (wie die LICENSE-Datei des Repositorys).
- Fixed: Topologie: verschachtelte Gäste (z. B. LXC hinter einer OPNsense-VM) überlagerten Geschwister; Gäste werden jetzt als Baum gesetzt, Gäste ohne eigene Kinder zuerst, sodass keine Linie durch einen fremden Knoten läuft.
- Fixed: PDF-Bericht brach bei Assets ganz ohne Angaben ab (leere Tabelle).
- Security: Updates: Token AES-256-GCM-verschlüsselt, nie angezeigt oder protokolliert und nur an api.github.com gesendet; Downloads nur von GitHub-Hosts, mit Größenlimit, SHA-256-Prüfung des Pakets und jeder enthaltenen Datei, sicheres Entpacken; das Repository steht in der root-eigenen Konfiguration, die Web-Oberfläche übergibt nur eine geprüfte Versionsnummer; kein Downgrade.

Version 1.0.0 – 17.12.2026
- Added: Globale Suche in der Kopfzeile (Taste „/“) über Assets, Netze, Dienste und Zugänge; Endpunkt GET /search.
- Added: Statusampel je Asset (erreichbar, länger nicht gesehen, fehlt, unbekannt, inaktiv) in Assetliste, Asset-Kopf und Topologie; SSH- und SNMP-Abfragen zählen als Lebenszeichen.
- Added: Übersicht mit Kreisdiagrammen „Assets nach Typ“, „Betriebssysteme“ und „Erreichbarkeit“, Kacheln für Quellen und Berichte, Karte „Erste Schritte“ für Administratoren.
- Added: Zugang auf weitere Assets kopieren; ein hinterlegtes Passwort wird je Kopie serverseitig neu verschlüsselt (POST /access-refs/{id}/copy).
- Added: „Alle Quellen jetzt abfragen“ (POST /discovery/run-all); laufende Abfragen werden übersprungen.
- Added: Assistent für neue Discovery-Quellen in vier Schritten; „Anlegen und abfragen“ startet die erste Abfrage sofort.
- Added: Berichte als Kurzfassung oder vollständig, Vorschau im Browser, Mehrfachlöschen (POST /reports/bulk-delete).
- Added: Topologie mit Seitenleiste zum gewählten Knoten und Export als PNG.
- Added: Wartungsaufgaben (Sitzungen und alte Jobs entfernen) unter Verwaltung › System.
- Changed: PDF-Bericht neu gestaltet: Titelseite mit Eckdaten, Inhaltsverzeichnis, „Auf einen Blick“, Inventartabelle nach Typ, Asset-Steckbriefe mit Kopfbalken und zweispaltigen Eigenschaften.
- Changed: Assetliste als Tabelle mit IP-Adresse, Betriebssystem, Host und „zuletzt gesehen“; Suche und Filter wirken sofort und stehen in der Adresse.
- Changed: Clients mit Sofortsuche; der Netzwerkscan bleibt bis zum Ende auf der Seite und zeigt danach nur die gefundenen Geräte, neue hervorgehoben.
- Changed: Freigabeliste getrennt in „Eindeutige Funde“ (vorausgewählt, ein Klick zum Übernehmen) und „Bitte prüfen“ (Zuordnung zum vorgeschlagenen Asset).
- Changed: Asset-Detail mit fünf statt sieben Reitern (Übersicht inkl. Schnittstellen, Dokumentation, Dienste & Zugänge, Systemdaten, Historie); gewählter Reiter steht in der Adresse.
- Changed: Jobs-Seite nur noch als Protokoll; Aktionen stehen dort, wo sie gebraucht werden. Worker-Kachel entfällt, stattdessen Warnung bei ausgefallenem Worker.
- Changed: Eigener Bestätigungsdialog statt der Browser-Abfrage bei allen Lösch- und Rücksetzaktionen.
- Changed: Alle Oberflächentexte in der Du-Form.
- Fixed: Sehr lange Werte (z. B. Hosts mit über 1 000 Gästen) brachen den PDF-Bericht ab; Zellen werden gekürzt, große Tabellen untereinander gesetzt.
- Security: Berichtsvorschau lockert die CSP nur für diese Antwort um object-src 'self'; Suche ohne Passwörter, mit maskierten Mustern; Kopieren von Zugängen nur für Admins, im Audit-Log ohne Wert.

Version 1.0.0 – 17.12.2026 (vorherige Stände desselben Tages)
- Added: Zugänge mit verschlüsseltem Passwort (AES-256-GCM); Kopieren in die Zwischenablage über das Asset oder die Zugangsliste, nur mit dem je Benutzer vergebenen Recht „Passwörter abrufen“; jeder Abruf im Audit-Log.
- Added: Diagramme „Betriebssysteme“ und „Assets nach Typ“ auf der Übersicht.
- Added: Seite Verwaltung › System mit Systemstatus, Programmversion und Job-Engine (vorher auf der Übersicht).
- Added: Logo und Favicon; Programmversion in der Fußzeile.
- Added: Gateway und DNS-Server des Proxmox-Hosts werden erfasst; Gäste ohne eigene Werte übernehmen sie (Gateway nur im eigenen Subnetz).
- Changed: Topologie im Stil eines Netzwerk-Controllers: Ebenen Firewall/Router – Switches – Geräte, Gäste untereinander unter dem Host, Symbole je Gerätetyp, Ports und Bridge/VLAN unter dem Gerätenamen statt auf den Linien.
- Changed: SNMP und Netzwerkscan als Reiter unter Discovery › Quellen.
- Changed: Freigabeliste zeigt Container-/VM-ID statt des internen Schlüssels.
- Changed: Asset-Übersicht zeigt die primäre Adresse ohne Präfix und die Subnetzmaske.
- Changed: Einheitliche Höhe aller Eingabefelder, Auswahllisten und Knöpfe; Hinweise stehen über dem Feld, damit Zeilen bündig abschließen.
- Changed: Nach „Gesamtbericht erstellen“ bleibt die Seite „Berichte“ geöffnet und zeigt den Fortschritt.
- Fixed: QR-Code der Zwei-Faktor-Anmeldung wurde nicht angezeigt (SVG ohne Namensraum).
- Fixed: Berichte ließen sich nicht löschen („Unbekannter Fehler“): Berichtsverzeichnis jetzt 2770, klare Meldung bei fehlenden Rechten.
- Fixed: Gateway und DNS-Server blieben bei Gästen ohne eigene Konfiguration leer.
- Fixed: „Mein Konto“ markierte fälschlich den Menüpunkt „Übersicht“.
- Fixed: Entwicklungs-Proxy ließ die Herkunftsprüfung scheitern.
- Security: Migration 0011 (Passwortfeld in Zugängen, Recht je Benutzer); Passwörter nie in Listen, Berichten oder Logs.
- Security: Firmenspezifischer Eintrag aus der Liste häufiger Passwörter entfernt.
- Added: update.sh für Aktualisierungen: Sicherung vorab, Installation, Prüfung von API, Version und Worker; bei einem Fehler automatisches Rollback auf die vorherige Version samt Datenbankstand.
- Added: Vollständige Dokumentation als PDF (docs/Nexora-Dokumentation.pdf) mit Installation, Bedienung, Architektur, Sicherheitskonzept, Testergebnissen und Changelog.
- Added: Last- und Grenzfalltests (300 Assets mit Verbindungen, 50 gleichzeitige Anfragen, Gesamtbericht) sowie Zugriffsschutz-Tests für alle neuen Endpunkte.
- Security: Sicherheitsprüfung 1.0.0 nach OWASP ASVS (docs/sicherheitspruefung-1.0.0.md).

Version 0.9.0 – 16.12.2026
- Added: PDF-Berichte: Gesamtdokumentation (Überblick, Hinweise, Netze, Verbindungen, Assets mit Diensten, Zugangsverweisen und Dokumentation) und Bericht je Asset mit Schnittstellen.
- Added: Seite „Berichte“ (Verwaltung) mit Download, Löschen und wöchentlichem Gesamtbericht als Zeitplan; Aufbewahrung einstellbar (Standard 90 Tage).
- Added: backup.sh (nexora-backup) sichert Datenbank, Konfiguration und optional Berichte; Prüfsumme, Aufbewahrung, Schlüssel-ID im Manifest; Master-Schlüssel nur getrennt per --export-key.
- Added: restore.sh (nexora-restore) mit Prüfsummen- und Archivprüfung, Sicherheitskopie des aktuellen Stands, Rechten für den Worker, Migrationen und Schlüsselprüfung.
- Added: Befehl `nexora-manage check-secrets` prüft, ob der Master-Schlüssel zur Datenbank passt.
- Added: systemd-Timer nexora-backup.timer für eine tägliche Sicherung (installiert, Aktivierung auf Wunsch).
- Added: Migration 0010 (Berichte, Zeitplan bericht.gesamt).
- Changed: Der Installer legt /var/lib/nexora/reports an und installiert fonts-dejavu-core für Umlaute und Sonderzeichen im PDF.
- Security: Berichte liegen nur im Berichtsverzeichnis; Dateinamen werden geprüft (kein Path Traversal); Download nur angemeldet; Archive mit Links oder unsicheren Pfaden werden bei der Wiederherstellung abgelehnt.

Version 0.8.0 – 16.12.2026
- Added: Dokumentation je Asset in Markdown (Reiter „Dokumentation“), sicher dargestellt ohne HTML und Bilder, mit Versionsschutz beim Speichern.
- Added: Dienstverzeichnis (Name, Adresse, Port, Protokoll, Beschreibung) am Asset und als Gesamtliste unter Inventar › Dienste.
- Added: Zugangsreferenzen (Name, Benutzer, Adresse, Ablageort, Notizen) – bewusst ohne Passwortfeld; erkennbare Passwörter in Notizen werden abgelehnt.
- Added: Home Assistant als Discovery-Quelle (Long-Lived Access Token, HTTPS oder HTTP mit Warnung): ein Asset mit Version, Integrationen, Bereichen, Geräten und durchsuchbarer Entitätenliste.
- Added: Hinweise auf der Übersicht: PBS auf dem gesicherten Host, fehlende, alte oder fehlgeschlagene Sicherungen, fehlgeschlagene Dienste, Sicherheitsupdates.
- Added: Migration 0009 (Dokumentation, Dienste, Zugangsreferenzen, Quellenart homeassistant, TLS-Modus none).
- Security: Links nur für http(s); Adressen mit Zugangsdaten werden abgelehnt; HTTP nur für Home Assistant und nie mit festgelegtem Zertifikat.

Version 0.7.0 – 16.12.2026
- Added: Topologie als interaktive Karte (Host/Gast mit Bridge und VLAN, LLDP, MAC-Tabelle, Netze) mit Filtern nach Verbindungsart, VLAN und Typ sowie Listenansicht.
- Added: Manuelle Verbindungen für Geräte ohne LLDP; sie bleiben bei jeder Discovery erhalten.
- Added: Netzwerkscan eines privaten Bereichs (bis /22) per TCP-Verbindungsaufbau ohne Sonderrechte; Treffer erscheinen in den Netzwerk-Clients mit offenen Ports und werden bekannten Assets zugeordnet.
- Added: Migration 0008 (Topologie-Kanten, Clients ohne MAC, offene Ports).
- Changed: Menü in Bereiche gegliedert: Übersicht, Inventar, Discovery (Quellen, Freigabe, Clients, Scan, SSH, SNMP), Verwaltung; „Mein Konto“ in der Kopfzeile.
- Security: Scans nur auf ausdrücklichen Start durch Admins, nur private Netze, ein Scan je Netz gleichzeitig, Audit-Eintrag.

Version 0.6.1 – 16.12.2026
- Added: SNMP v1 für ältere Geräte (viele Drucker); Tabellen werden dort per GETNEXT gelesen.
- Added: Diagnosebefehl `sudo nexora-manage snmp-test <IP> --community <Wert>` (prüft v1 und v2c) bzw. `--profile <Name>`; zeigt die Originalmeldung von pysnmp.
- Added: Der Installer richtet `/usr/local/sbin/nexora-manage` ein; Verwaltungsbefehle laufen damit per sudo als Dienstbenutzer.
- Added: Migration 0007 (SNMP-Version 1 in Profilen).
- Changed: Bei ausbleibender SNMP-Antwort nennt Nexora die typischen Ursachen (Version, Verfahren, Community/Benutzer, Zugriffsliste am Gerät, Firewall UDP 161) statt nur „keine Antwort“.
- Changed: Neue v3-Profile schlagen SHA-1/AES-128 vor, weil viele Geräte SHA-256 nicht beherrschen; stärkere Verfahren bleiben wählbar.

Version 0.6.0 – 16.12.2026
- Added: OPNsense als Discovery-Quelle (API, nur lesend, Zertifikat festgelegt wie bei Proxmox): Firewall mit Schnittstellen, VLANs und Adressen; DHCP-Leases (Dnsmasq, Kea oder ISC) und ARP-Tabelle.
- Added: Netze aus den OPNsense-Schnittstellen werden automatisch angelegt und aktuell gehalten (Name, VLAN, Gateway); von Hand angelegte Netze bleiben unberührt, von Hand geänderte Felder werden gesperrt.
- Added: Liste „Netzwerk-Clients“ mit unbekannten Geräten aus DHCP und ARP (IP, MAC, Hostname, Hersteller, zuletzt gesehen); Übernahme als Asset per Mehrfachauswahl samt MAC und IP, Ignorieren und Wiederherstellen; Einträge entfallen nach 30 Tagen ohne Kontakt.
- Added: SNMP v2c und v3 (SHA/SHA-256/SHA-512, AES/AES-256) mit wiederverwendbaren Profilen; Zugangsdaten verschlüsselt.
- Added: Netzwerkgeräte per SNMP: Systemdaten, Ports mit Status und Geschwindigkeit, Port-VLAN, VLAN-Namen, IP-Adressen, MAC-Adresstabelle (BRIDGE- und Q-BRIDGE-MIB) und LLDP-Nachbarn.
- Added: „Gerät hinzufügen“ per IP (fragt sysName und Beschreibung ab und schlägt den Typ vor), Einschalten vorhandener Assets per Mehrfachauswahl, Zeitplan für alle Geräte (Standard stündlich).
- Added: Verbindungen zwischen Geräten: LLDP-Nachbarn und per MAC-Tabelle erkannte Endgeräte je Switch-Port, mit Zuordnung zu Assets; Anzeige am Switch und am angeschlossenen Gerät. Uplink-Ports werden nicht als Anschluss gewertet.
- Added: LLDP-Nachbarn mit Managementadresse, die noch kein Asset sind, erscheinen als Vorschlag zum Hinzufügen.
- Added: Migration 0006 (SNMP-Profile und -Ziele, Verbindungen, Netzwerk-Clients, Herkunft und gesperrte Felder bei Netzen, Quellenart opnsense).
- Changed: Übersicht weist auf unbekannte Geräte im Netz hin.
- Security: SNMP-Ziele unterliegen derselben Adressprüfung wie API- und SSH-Ziele; nur GET/GETBULK; Obergrenze für Tabellenzeilen; Zugangsdaten nie in API-Antworten oder Audit-Log.

Version 0.5.0 – 16.12.2026
- Added: SSH-Discovery für Debian-Systeme (Proxmox-Host, PBS, Container, VMs, Server) über das Lesekonto nexora-ro: Betriebssystem, Kernel, CPU, RAM, Pakete mit verfügbaren Updates (Sicherheitsupdates gekennzeichnet), Dienste mit Zustand und Autostart, offene Ports, Netzwerk, Gateway und DNS-Server.
- Added: nexora-helper (nur lesend, per sudo genau „nexora-helper inventory“): offene Ports mit Prozess, Docker-Container und Compose-Projekte.
- Added: Nexora erzeugt ein eigenes Ed25519-Schlüsselpaar (verschlüsselt gespeichert, Wechsel möglich) und liefert ein Setup-Skript je Ziel. Das Skript richtet Konto, Schlüssel (nur von der Adresse von Nexora, mit restrict), Helper und sudo-Regel ein und lässt sich mit --remove rückgängig machen.
- Added: Hostkey-Verwaltung: Beim ersten Kontakt liest Nexora den Hostkey ohne Anmeldung und nutzt ihn erst nach Bestätigung; danach wird er strikt geprüft. Ändert er sich, wird nicht angemeldet und der neue Schlüssel zur Bestätigung angezeigt.
- Added: Seite SSH mit Mehrfachauswahl (ein-/ausschalten, Hostkeys gesammelt bestätigen, abfragen), Zeitplan für alle Ziele (Standard stündlich) und Reiter „System“ am Asset (Pakete mit Suche, Dienste, Ports, Container) samt SSH-Zugang.
- Added: Paketbestand je Asset in der Datenbank; Änderungen (neu, entfernt, aktualisiert) zusammengefasst in der Historie.
- Added: Asset-Übersicht mit Netzwerkdaten: primäre Adresse, Subnetz, Gateway und DNS-Server mit Herkunft (vom System, aus Proxmox, aus dem Netz).
- Added: Netze haben DNS-Server; Proxmox liefert Gateway und Nameserver aus LXC- und Cloud-Init-Konfiguration.
- Added: Freigabeliste mit Mehrfachauswahl: ausgewählte oder alle Funde übernehmen bzw. ignorieren; Fehler einzelner Funde betreffen die übrigen nicht.
- Added: Migration 0005 (SSH-Schlüssel, Ziele, Pakete, DNS-Server je Netz, Zeitplan).
- Changed: Wird ein Proxmox-Knoten übernommen oder zugeordnet, werden seine bereits erfassten Gäste (LXC und VMs) sofort untergeordnet; beim Übernehmen mehrerer Funde kommt der Knoten zuerst.
- Changed: Keine Beispielwerte mehr in leeren Eingabefeldern der Asset-Seiten; wo nötig erklärt ein Hinweis das Format.
- Fixed: Antworten mit chunked-Übertragung über 64 KiB wurden von der Proxmox-Abfrage fälschlich abgelehnt; das Einlesen arbeitet jetzt in linearer Zeit statt quadratisch.
- Security: SSH-Ziele werden wie API-Ziele geprüft (kein Loopback, Link-Local usw.); nur feste, lesende Befehle; Zeit- und Größenlimit je Befehl; kein Agent, keine Weiterleitungen, keine lokale SSH-Konfiguration.

Version 0.4.0 – 16.12.2026
- Added: Discovery-Quellen für Proxmox VE und Proxmox Backup Server mit reinem Lese-Token (PVEAuditor bzw. Audit); Anlegen, Bearbeiten, Löschen, Intervall je Quelle (5 bis 10080 Minuten oder nur manuell), manueller Start.
- Added: Zertifikatsprüfung vor dem Anlegen: Nexora zeigt Fingerabdruck, Aussteller und Gültigkeit; gespeichert wird erst nach Bestätigung. Alternativ Prüfung über die System-CAs (für ACME-Zertifikate).
- Added: Proxmox VE: Knoten (Version, Kernel, CPU, RAM, Netzwerk mit Bridges und Adressen), VMs und Container mit Schnittstellen (MAC, Bridge, VLAN, MTU), IP-Adressen (Container-Konfiguration, laufende Container, Gast-Agent), CPU, RAM, Disk, Betriebssystem, Tags, Autostart und Zustand; Vorlagen werden übersprungen.
- Added: PBS: Version, Datastores mit Belegung und der Sicherungsstand je Gast (Anzahl, letzte Sicherung, Prüfstatus, Größe, Schutz, Ablage) als Eigenschaft „backup“ samt Anzeige am Asset.
- Added: Freigabeliste für neue Funde: als neues Asset übernehmen, einem vorhandenen Asset zuordnen (mit Vorschlag über MAC-, IP-Adresse oder Hostnamen) oder ignorieren. Optional „automatisch übernehmen“ je Quelle.
- Added: Abgleich mit dem Bestand: Wiedererkennung über stabile Schlüssel, Gäste unter ihrem Knoten, Änderungen in der Historie (Quelle Discovery); von Hand gepflegte Felder, Schnittstellen, Adressen und Eigenschaften bleiben unangetastet.
- Added: Nicht mehr gefundene Assets werden als „Nicht mehr gesehen“ markiert, aber nie gelöscht; bei erneutem Fund wieder aktiv. Unvollständige Läufe markieren nichts.
- Added: Übersicht weist auf offene Funde, fehlerhafte Quellen und nicht mehr gesehene Assets hin; Zeitpläne zeigen den Namen der Quelle.
- Added: Migration 0004 (Discovery-Quellen, Freigabeliste, Identitätstyp „external“).
- Changed: Endgültige Fehler (ungültiges Token, geändertes Zertifikat, nicht erlaubte Adresse) beenden einen Job sofort ohne erneute Versuche.
- Fixed: Ab der sechsten Job-Anlage über dieselbe Datenbankverbindung schlug die Duplikatprüfung mit einem internen Fehler fehl (partieller Index bei generischem Abfrageplan nicht gefunden).
- Security: Der Fingerabdruck wird vor dem Senden des API-Tokens geprüft; bei Abweichung wird kein Token übertragen.
- Security: Ziele werden vor der Verbindung aufgelöst und geprüft (kein Loopback, Link-Local, Multicast, reservierte Adressen); nur GET auf /api2/json, keine Weiterleitungen, Größen- und Zeitlimit je Antwort, mindestens TLS 1.2.
- Security: API-Token werden verschlüsselt gespeichert, nie ausgegeben und nicht in Audit-Log oder Job-Protokoll geschrieben.

Version 0.3.1 – 16.12.2026
- Changed: install.sh wird ohne Argumente gestartet und fragt Hostname und IP-Adresse ab. Bei einer Aktualisierung schlägt es die bisherigen Werte vor (Enter übernimmt sie) und fragt, ob sie beibehalten werden sollen.
- Changed: Bei der Erstinstallation schlägt install.sh den Hostnamen und die IP-Adresse des Systems vor; ungültige Eingaben werden erneut abgefragt; vor dem Start erscheint eine Zusammenfassung zur Bestätigung.
- Added: Die Werte werden in /etc/nexora/install.conf gespeichert; Installationen bis 0.3.0 übernehmen sie aus der von Nexora verwalteten Caddy-Konfiguration.
- Added: Optionen für automatisierte Läufe: --yes (ohne Rückfragen), --hostname, --address, --no-address.
- Added: Automatische Tests für die Abfragen des Installationsskripts (18 Fälle).

Version 0.3.0 – 16.12.2026
- Added: Assets mit Typ, Status, Hierarchie (z. B. Proxmox-Host → Gäste), Hostname, Standort, Hersteller, Modell, Seriennummer, Tags und Beschreibung.
- Added: Schnittstellen (MAC, MTU, VLANs, Bridge) und IP-Adressen je Asset; primäre Adresse; Hinweis bei doppelt vergebenen IP-Adressen.
- Added: Netze (VLAN, CIDR, Gateway, Zweck) mit automatischer Zuordnung der IP-Adressen zum spezifischsten Netz und Anzeige der Belegung.
- Added: Frei definierbare Eigenschaften (Schlüssel/Wert) je Asset.
- Added: Änderungshistorie je Asset (wer, wann, was, alt → neu); bleibt nach dem Löschen erhalten und ist per Trigger unveränderlich.
- Added: Suche über Name, Hostname, Beschreibung, IP- und MAC-Adresse; Filter nach Typ, Status, Tag und übergeordnetem Asset.
- Added: Job-Engine mit Warteschlange in PostgreSQL, eigenem Worker-Dienst (nexora-worker), Leases, Heartbeat, Wiederholung idempotenter Jobs mit Backoff, Abbruch und Protokoll je Job.
- Added: Scheduler im Worker mit Wartungsjobs (abgelaufene Sitzungen alle 15 Minuten, alte Jobs täglich).
- Added: Seiten Assets, Netze, Jobs sowie Kennzahlen und Status der Job-Engine in der Übersicht.
- Added: Migration 0003 (Bestand und Job-Engine).
- Changed: Eigene Sitzung beenden (Mein Konto) meldet sofort ab und führt zur Anmeldung.
- Changed: Die Oberfläche prüft die Sitzung jede Minute und beim Zurückkehren zum Tab; auf einem anderen Gerät beendete Sitzungen werden so zeitnah abgemeldet.
- Changed: Der Installer legt Benutzer und Datenbankrolle nexora-worker an; die Konfigurationsdatei ist lesbar für alle Dienste (0644, ohne Geheimnisse).
- Fixed: Nach dem Abmelden konnte die Oberfläche mit veralteten Daten angemeldet bleiben (Zwischenspeicher wurde vom aktiven Beobachter getrennt).
- Security: Der Worker arbeitet mit eigener Datenbankrolle ohne Rechte zur Schemaänderung.
- Security: Nicht idempotente Jobs werden nach einem Ausfall nie automatisch wiederholt (Status „unterbrochen“).

Version 0.2.0 – 16.12.2026
- Added: Anmeldung mit Benutzername und Passwort; serverseitige Sitzungen mit Leerlauf-Timeout (30 Minuten) und Höchstdauer (12 Stunden).
- Added: Optionale Zwei-Faktor-Anmeldung (TOTP) mit QR-Code, zehn Wiederherstellungscodes, Deaktivierung und Erneuerung der Codes.
- Added: Rollen Administrator und Nur lesen; Benutzerverwaltung (anlegen mit Startpasswort, Rolle und Status ändern, Passwort und 2FA zurücksetzen, löschen).
- Added: Pflicht zum Passwortwechsel nach Startpasswort oder Zurücksetzen.
- Added: Übersicht und Beenden der eigenen Sitzungen.
- Added: Audit-Log aller sicherheitsrelevanten Aktionen mit Filter und Seitenweise-Laden.
- Added: Verschlüsselter Speicher für Geheimnisse (AES-256-GCM, Master-Schlüssel als Datei).
- Added: Kommandos nexora-manage create-admin und reset-password (Notfallzugang).
- Added: Weboberfläche mit Anmeldung, Navigation, Bereichen Mein Konto, Benutzer und Audit-Log.
- Added: Migration 0002 (Benutzer, Sitzungen, Wiederherstellungscodes, Geheimnisse, Audit-Log).
- Changed: Der Installer erzeugt den Master-Schlüssel, die Gruppe nexora-secrets und beim ersten Lauf den Administrator „admin“.
- Changed: OpenAPI-Beschreibung in Produktion nur für Administratoren unter /api/v1/system/openapi.json.
- Security: Passwörter mit Argon2id (64 MiB, 3 Durchläufe); Prüfung gegen Mindestlänge und häufige Passwörter; Unicode-Normalisierung.
- Security: Kontosperre nach 10 Fehlversuchen für 15 Minuten; Ratenbegrenzung je IP-Adresse; gleiche Antwortzeit für unbekannte Benutzer.
- Security: Session- und CSRF-Cookies mit __Host-Präfix, Secure und SameSite=Strict; CSRF-Token für alle schreibenden Anfragen.
- Security: Schreibende API-Anfragen nur mit passender Herkunft (Origin), als JSON und bis 1 MiB.
- Security: TOTP-Codes sind nicht wiederverwendbar; das Audit-Log ist per Datenbank-Trigger unveränderlich.
- Security: cryptography auf 50.0.2 aktualisiert (PYSEC-2026-3552).
- Security: Schutz des letzten Administrators gegen gleichzeitige Änderungen abgesichert.

Version 0.1.0 – 16.12.2026
- Added: Projektgrundgerüst mit Backend (Python 3.13, FastAPI), Frontend (React, TypeScript, Vite, Tailwind CSS) und Deployment-Dateien.
- Added: Konfiguration aus TOML-Datei und Umgebungsvariablen mit strikter Validierung (unbekannte Schlüssel werden abgelehnt).
- Added: Strukturiertes JSON-Logging mit Request-ID.
- Added: Einheitliches Fehlerformat nach RFC 9457 (application/problem+json).
- Added: PostgreSQL-Anbindung (SQLAlchemy 2, asyncpg) und Alembic-Migrationen; erste Migration mit Tabelle app_setting und Installations-ID.
- Added: Öffentlicher Health-Endpunkt GET /api/v1/health.
- Added: Kommandozeile nexora-manage (serve, migrate, check-config, status, version).
- Added: Weboberfläche mit Systemstatus und Dark Mode (System, Hell, Dunkel), Mobile First.
- Added: Installationsskript für Debian 13 mit systemd-Dienst und Caddy (TLS über interne CA).
- Added: Build-Skript für ein Offline-Release-Archiv mit Prüfsummen.
- Added: CI-Workflow mit Lint, Typprüfung, Tests, Abhängigkeitsprüfung und shellcheck.
- Security: Logs maskieren Passwörter, Tokens, private Schlüssel und Zugangsdaten in URLs.
- Security: Fehlermeldungen geben weder Stacktraces noch Eingabewerte zurück.
- Security: Sicherheits-Header für API und Weboberfläche, strikte Content Security Policy ohne Inline-Skripte.
- Security: Die API lauscht nur auf Loopback; systemd-Härtung des Dienstes.
