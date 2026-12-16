# Sicherheitsprüfung Nexora 0.6.0 (Phase 6: OPNsense, SNMP/LLDP, Netzwerk-Clients)

Stand: 16.12.2026. Neue Angriffsflächen in dieser Version:

- API-Zugang zur OPNsense
- SNMP-Zugangsdaten und UDP-Abfragen
- Verarbeitung von Daten aus Netzgeräten (LLDP, MAC-Tabellen, DHCP, ARP)
- neue Endpunkte für Profile, Geräte und Clients

## Bedrohungsmodell

- Angreifer im Netz gibt sich als OPNsense aus, um den API-Schlüssel abzugreifen.
- Mitlesen von SNMP-Verkehr.
- Ein kompromittiertes Netzgerät oder ein Gerät im Netz liefert manipulierte LLDP-, DHCP- oder ARP-Daten. Beispiele: Hostname mit Skript, falscher Name eines bekannten Servers.
- Missbrauch der Prüffunktion für Abfragen an fremde Ziele.
- Read-only-Benutzer versucht Änderungen.

## Ergebnisse

1. **API-Schlüssel der OPNsense**: Schweregrad hoch, Status umgesetzt.
   - Verbindung und Fingerabdruck-Prüfung wie bei Proxmox: Der Fingerabdruck wird geprüft, bevor das Authorization-Header gesendet wird (gleicher Client, gleiche Tests).
   - Nur GET auf Pfade unter `/api/`. Pfade mit `..` werden abgelehnt.
   - Key und Secret werden als Base64-Zeichen validiert. Header-Injection ist damit ausgeschlossen.
   - Die Anleitung nennt ausschließlich lesende Rechte.
   - **Nicht überprüfbar:** Die genauen Rechtebezeichnungen der installierten OPNsense-Version. Fehlende Rechte führen nur zu Hinweisen, deshalb bei der Abnahme die minimale Rechteliste bestätigen.

2. **SNMP v2c überträgt die Community im Klartext**: Schweregrad mittel, Status gemindert und akzeptiert.
   - v2c ist auf Wunsch möglich (Konzept: v2c/v3). Die Oberfläche markiert v2c-Profile als „unverschlüsselt“ und empfiehlt v3.
   - Für v3 ist Authentifizierung Pflicht. Schlüssel müssen mindestens 8 Zeichen haben, wie es RFC 3414 vorgibt.
   - Real geprüft gegen net-snmp 5.9: v2c funktioniert, v3 mit SHA-256/AES funktioniert, ein falscher v3-Schlüssel wird als „abgelehnt“ erkannt. Bei einer falschen Community antwortet das Gerät nicht, das erscheint als Zeitüberschreitung.

3. **Schutz der SNMP-Zugangsdaten**: Schweregrad hoch, Status umgesetzt.
   - Speicherung verschlüsselt (AES-256-GCM), nie in API-Antworten.
   - Im Audit-Log stehen nur Name, Version und die Liste geänderter Felder. Das ist mit Tests belegt.
   - Beim Ändern wird das alte Geheimnis gelöscht.
   - Ein Profil, das noch genutzt wird, lässt sich nicht löschen.

4. **Ziele und SSRF**: Schweregrad mittel, Status umgesetzt.
   - SNMP-Ziele durchlaufen dieselbe Adressprüfung wie API und SSH: kein Loopback, Link-Local, Multicast und keine reservierten Adressen.
   - Die Prüffunktion („Abfragen“) ist nur für Admins und liest nur sysName, sysDescr und sysObjectID.
   - Zeitlimit und Wiederholungen sind begrenzt, ebenso die Zeilen je Walk (50 000).
   - Ein Netzwerkscan findet nicht statt. Unbekannte Geräte kommen nur aus DHCP, ARP und LLDP, wie im Konzept festgelegt.

5. **Manipulierte Gerätedaten**: Schweregrad mittel, Status umgesetzt.
   - Alle Texte werden auf druckbare Zeichen bereinigt und gekürzt.
   - MAC- und IP-Adressen sowie Hostnamen werden streng geprüft. Ungültige Werte werden verworfen.
   - Die Ausgabe in der Oberfläche erfolgt als Text (React, CSP).
   - Ein LLDP- oder DHCP-Name allein legt kein Asset an und ändert keines. Er erscheint nur als Vorschlag oder in der Client-Liste. Die Zuordnung zu einem Asset läuft bevorzugt über die MAC-Adresse.
   - **Verbleibendes Risiko:** Ein Gerät kann per LLDP einen fremden sysName senden und so in der Verbindungsanzeige als falscher Nachbar erscheinen. Das ist nur eine Anzeige ohne Folgeaktionen. Gegenmaßnahme ist LLDP nur auf vertrauenswürdigen Ports.

6. **Datenmenge**: Schweregrad niedrig, Status umgesetzt.
   - Höchstens 5000 Clients je Lauf.
   - Höchstens 5000 MAC-Tabelleneinträge an Endgeräte-Ports. Uplink-Ports zählen nicht, damit nicht das halbe Netz an einem Port hängt.
   - Clients ohne Kontakt entfallen nach 30 Tagen.

7. **Zugriffskontrolle**: Status geprüft.
   - Lesen ist für beide Rollen erlaubt.
   - Nur für Admins: Profile, Prüfung, Gerät hinzufügen, Ein- und Ausschalten, Abfragen, Clients übernehmen oder ignorieren.
   - Tests mit 403 für Read-only liegen vor.
   - Für Änderungen an Profilen und Zielen gilt die Versionsprüfung.

8. **Verlässlichkeit bei Fehlern**: Status umgesetzt.
   - Endgültige Fehler beenden den Job ohne neue Versuche: abgelehnte v3-Anmeldung, fehlende Adresse, ungültige OPNsense-Schlüssel (401).
   - Zeitüberschreitungen werden mit Backoff wiederholt.
   - Unvollständige Läufe ersetzen keine Verbindungen.

## Abhängigkeiten

- Neu: `pysnmp` 7.1 (lextudio) und `pyasn1`.
- `pip-audit`: keine bekannten Schwachstellen.
- `npm audit`: 0 Schwachstellen.

## Nicht überprüfbar in dieser Umgebung

- Echte OPNsense. Antwortformate und Rechte wurden mit nachgebildeten Antworten getestet; die Endpunkte unterscheiden sich je nach Version und DHCP-Dienst.
- Echte Switches mit LLDP und MAC-Tabellen. Getestet wurde mit aufgezeichneten Daten (BRIDGE-, Q-BRIDGE-, LLDP-MIB). Das Protokoll selbst wurde gegen ein echtes snmpd geprüft.
- Unterschiedliche Port-Zuordnungen (lldpLocPortNum ↔ ifIndex) bei einzelnen Herstellern.
