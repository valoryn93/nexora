# Sicherheitsprüfung Nexora 1.0.0 (Phasen 7–10 und Gesamtbetrachtung)

Stand: 16.12.2026, Nachtrag 17.12.2026 (Passwörter in Zugängen, Berichtsrechte). Grundlage: OWASP ASVS 4.0.3 (Stufe 2, soweit für eine selbst
gehostete Single-Tenant-Anwendung zutreffend) und OWASP Top 10 2021. Die Einzelprüfungen
der Phasen 2 bis 6 stehen in `sicherheitspruefung-0.2.0.md` bis `-0.6.0.md` und gelten
weiter; hier sind die neuen Angriffsflächen und die Gesamtbewertung dokumentiert.

Neue Angriffsflächen seit 0.6.1:

- Netzwerkscan (aktive Verbindungen ins Netz)
- Topologie und manuelle Kanten
- Markdown-Dokumentation, Dienste mit Links, Zugangsreferenzen
- Home Assistant als Quelle (auch über HTTP), POST an die HA-API
- PDF-Berichte (Dateien auf der Platte, Download)
- backup.sh, restore.sh, update.sh (laufen als root)

## Bedrohungsmodell

- Angemeldeter Read-only-Benutzer versucht Änderungen, Scans oder Berichte auszulösen.
- Angreifer im Netz liefert manipulierte Namen (DHCP, LLDP, Home Assistant), um XSS in
  der Oberfläche oder Markup-Injection im PDF auszulösen.
- Admin oder Angreifer mit Admin-Sitzung nutzt Nexora als Scanner gegen fremde Netze (SSRF).
- Manipuliertes Sicherungsarchiv (Pfade, Links) beim Wiederherstellen als root.
- Mitlesen des Home-Assistant-Tokens bei HTTP.
- Ablage von Passwörtern in Freitextfeldern.

## Ergebnisse

1. **Zugriffskontrolle der neuen Endpunkte** (ASVS V4): Schweregrad hoch, Status umgesetzt
   und getestet.
   - Alle Lese-Endpunkte (Topologie, Hinweise, Dienste, Zugänge, Berichte, Download,
     Dokumentation) verlangen eine Anmeldung (Test: anonym → 401).
   - Alle schreibenden Endpunkte verlangen die Rolle Admin und ein gültiges CSRF-Token
     (Test: Read-only → 403, Admin ohne Token → 403 `csrf_failed`).
   - Änderungen an Dokumentation, Diensten und Zugängen erfordern If-Match (412 bei
     veralteter Version, 428 ohne Header).

2. **XSS über Dokumentation und Fremddaten** (ASVS V5.3): Schweregrad hoch, Status umgesetzt.
   - Markdown wird mit react-markdown ohne rohes HTML (`skipHtml`) dargestellt; Bilder
     sind abgeschaltet (keine externen Abrufe, kein Tracking).
   - Links nur mit http(s), mailto oder Anker; `javascript:` wird entfernt (Frontend-Test).
     Dienste und Zugänge zeigen Adressen nur bei http(s) als Link, sonst als Text.
   - Namen aus DHCP, LLDP und Home Assistant werden von React als Text ausgegeben; die
     Topologie-Karte (Cytoscape) zeichnet auf Canvas und interpretiert kein HTML.
   - Die strikte CSP (keine Inline-Skripte, keine Inline-Styles) bleibt unverändert.

3. **Markup-Injection im PDF**: Schweregrad mittel, Status umgesetzt.
   - Alle Texte werden vor der Übergabe an ReportLab maskiert. Ein Test rendert Namen wie
     `nas <script>` und Dokumentation mit `<font color=red>` und prüft, dass sie als Text
     erscheinen.

4. **Netzwerkscan als SSRF- oder Angriffswerkzeug** (ASVS V12.6): Schweregrad mittel,
   Status gemindert.
   - Nur Admins, nur auf ausdrücklichen Start; jeder Start steht im Audit-Log.
   - Nur private IPv4-Netze (RFC 1918), höchstens /22, kein Loopback, Link-Local,
     Multicast oder öffentliche Adressen (Tests).
   - Höchstens 100 Ports; je Netz läuft höchstens ein Scan (409).
   - Nur TCP-Verbindungsaufbau, keine Nutzdaten, keine Sonderrechte (keine Raw-Sockets,
     die Dienste behalten `CapabilityBoundingSet=` leer).
   - **Restrisiko:** Ein Scan kann von IDS/IPS als Angriff gewertet werden; die Oberfläche
     weist darauf hin.

5. **Home-Assistant-Token** (ASVS V9): Schweregrad mittel, Status gemindert und akzeptiert.
   - Das Token wird verschlüsselt gespeichert (AES-256-GCM) und nie ausgegeben.
   - Bei HTTPS gelten Zertifikatsprüfung bzw. Fingerabdruck wie bei Proxmox; der
     Fingerabdruck wird vor dem Senden des Tokens geprüft.
   - HTTP ist nur für Home Assistant erlaubt, nie zusammen mit einem festgelegten
     Zertifikat; der TLS-Modus folgt immer der Adresse (Tests). Oberfläche und Lauf-Log
     warnen vor der Klartextübertragung.
   - POST geht nur an `/api/template` mit einer fest im Code stehenden Vorlage, nie mit
     Benutzereingaben.
   - **Restrisiko:** Bei HTTP kann das Token im Netz mitgelesen werden. Empfehlung: HTTPS
     in Home Assistant aktivieren.

6. **Passwörter in Zugängen** (ASVS V8.3, V6.2): Schweregrad hoch, Status umgesetzt
   (Nachtrag 17.12.2026, auf Wunsch des Betreibers).
   - Passwörter werden mit AES-256-GCM und Zweckbindung (AAD `access_ref.password`) im
     Secret-Speicher abgelegt; die Datenbank enthält nur den Geheimtext (Test).
   - Listen, Detailansichten, Berichte und Logs zeigen nur „Passwort hinterlegt“.
   - Abruf ausschließlich per `POST /access-refs/{id}/reveal` (CSRF-geschützt) und nur für
     Benutzer mit dem Recht „Passwörter abrufen“, das ein Admin je Benutzer vergibt
     (Standard: aus, auch für Admins). Antwort mit `Cache-Control: no-store`.
   - Jeder Abruf erzeugt den Audit-Eintrag `access_ref.password_revealed` ohne den Wert (Test).
   - Ändern ersetzt das Geheimnis, Entfernen und Löschen des Zugangs löschen es (Tests).
   - Passwort-Muster in Notizen und anderen Klartextfeldern werden weiterhin abgelehnt.
   - **Restrisiko:** Inhalte der Zwischenablage liegen außerhalb von Nexora; eine offene
     Sitzung mit diesem Recht erlaubt das Kopieren (Sitzungen laufen nach 30 Minuten
     Inaktivität ab). Sicherungsarchive enthalten die Geheimtexte; ohne den getrennt
     verwahrten Master-Schlüssel sind sie nicht lesbar.

7. **Berichtsdateien und Download** (ASVS V12.3, V12.5): Schweregrad mittel, Status umgesetzt.
   - Dateinamen erzeugt der Server; die Datenbank erlaubt nur `[A-Za-z0-9._-]+.pdf`.
   - Beim Ausliefern wird der Pfad aufgelöst und muss direkt im Berichtsverzeichnis liegen
     (Test mit `../`, versteckten Dateien und Unterordnern).
   - Antwort mit `Content-Disposition: attachment`, `nosniff`, `Cache-Control: no-store`.
   - Dateien 0640 (Worker schreibt, Gruppe der API liest); Verzeichnis 2770, damit die API
     Berichte löschen kann (Fehler bis 17.12.2026: 2750 → Löschen schlug fehl);
     `/var/lib/nexora` 0711 (kein Auflisten). Der Worker darf nur dort schreiben
     (`ReadWritePaths`).
   - Berichte enthalten keine Passwörter oder Tokens, aber Aufbau und Adressen des
     Netzes; das Titelblatt kennzeichnet sie als vertraulich.

8. **Sicherung und Wiederherstellung** (ASVS V14, Betrieb): Schweregrad hoch, Status umgesetzt.
   - Archive 0600, Zielverzeichnis 0700; SHA-256-Prüfsumme wird vor dem Entpacken geprüft.
   - Archive mit Links, Gerätedateien, absoluten Pfaden oder `..` werden abgelehnt; Entpacken
     ohne Eigentümer und Rechte aus dem Archiv (Tests).
   - Der Master-Schlüssel ist nie im Archiv; nur seine Prüfsummen-ID. Export nur ausdrücklich,
     ohne Überschreiben vorhandener Dateien.
   - Vor dem Überschreiben entsteht eine Sicherheitskopie der aktuellen Datenbank; schlägt sie
     fehl, wird nichts verändert.
   - Nach der Wiederherstellung prüft `check-secrets`, ob der Schlüssel passt.
   - Lösch-Operationen der Skripte nutzen `${VAR:?}`, damit leere Variablen nie zu einem
     Löschen außerhalb des Zielverzeichnisses führen.

9. **Aktualisierung**: Schweregrad mittel, Status umgesetzt.
   - update.sh sichert vorab; bei Fehlern (Installation, Health-Check, Version, Worker)
     wird die vorherige Version aktiviert und die Datenbank zurückgespielt (Tests mit
     vier Fehlerfällen).

10. **Verfügbarkeit / Last**: Schweregrad niedrig, Status geprüft.
    - 300 Assets mit Adressen und 300 MAC-Verbindungen: Asset-Liste 0,05 s, Topologie 0,14 s,
      50 gleichzeitige Anfragen erfolgreich, Gesamtbericht 2,2 s (Testumgebung).
    - Obergrenzen: Dokumentation 200 000 Zeichen, HA-Entitäten 5 000, Geräte 2 000,
      API-Antworten der Quellen 16 MiB.

## Nachprüfung 17.12.2026 (Bedienungsrunde)

Geprüft wurden die neuen Endpunkte und Oberflächenteile aus Sicht eines angemeldeten
Read-only-Benutzers und eines Angreifers ohne Sitzung.

| Nr. | Bereich | Befund | Schwere | Maßnahme | Test |
| --- | --- | --- | --- | --- | --- |
| N1 | GET /search | Mögliche Datenabfrage ohne Anmeldung oder über Platzhalter (`%`, `_`) | mittel (potenziell) | nur angemeldet; Muster werden maskiert; mindestens 2, höchstens 100 Zeichen; je Gruppe 8 Treffer; Zugänge ohne Passwort | `test_global_search`, `test_search_requires_login` |
| N2 | POST /access-refs/{id}/copy | Weitergabe eines Passworts an fremde Datensätze | mittel (potenziell) | nur Admin mit CSRF-Token; Wert bleibt serverseitig und wird je Kopie neu verschlüsselt; höchstens 200 Ziele; unbekannte Ziele brechen ohne Teilanlage ab; Audit ohne Wert | `test_copy_access_with_encrypted_password` |
| N3 | Berichtsvorschau (`?inline=true`) | Lockerung der CSP für den PDF-Betrachter | gering | nur für diese Antwort `object-src 'self'`, weiter `default-src 'none'`, `frame-ancestors 'none'`, nosniff; Datei vom Server erzeugt; Link mit `rel="noopener noreferrer"` | `test_report_flow` |
| N4 | POST /reports/bulk-delete | Pfadmanipulation über IDs | gering | IDs nur als UUID; Pfad wie bisher über `path_of` geprüft; Fehler je Bericht gesammelt, nichts wird still übergangen | `test_bulk_delete_collects_errors` |
| N5 | POST /discovery/run-all | Lastspitze durch Mehrfachaufruf | gering | nur Admin; laufende Abfragen werden über den Dedupe-Schlüssel übersprungen | `test_run_all_sources` |
| N6 | Oberfläche | XSS über Suchtreffer, Dialogtexte, Diagrammbeschriftungen | gering (potenziell) | React gibt alle Werte als Text aus; kein `dangerouslySetInnerHTML`; Farben als Klassen, keine Inline-Styles (CSP unverändert) | Vitest, Sichtprüfung |
| N7 | localStorage | Ablage sensibler Daten | – | nur das Ausblenden der „Ersten Schritte“ (Wert „1“), Zugriff in try/catch | Code-Durchsicht |
| N8 | PDF-Bericht | Abbruch bei sehr langen Werten (Verfügbarkeit) | gering | Zellen auf 1 200 Zeichen gekürzt, große Tabellen untereinander | `test_load` |

Keine bestätigte Schwachstelle offen.

## Gesamtbewertung nach ASVS-Kapiteln

| Kapitel | Bewertung |
| --- | --- |
| V2 Authentifizierung | Argon2id, Sperre nach Fehlversuchen, TOTP optional, Wiederherstellungscodes (Phase 2) |
| V3 Sitzungen | `__Host-`-Cookies, Secure, SameSite=Strict, Sitzungscookie HttpOnly, Leerlauf- und Höchstdauer |
| V4 Zugriffskontrolle | zwei Rollen, serverseitig je Endpunkt geprüft, Tests für alle Endpunkte |
| V5 Eingaben | Pydantic-Schemas mit Längen- und Formatgrenzen, keine SQL-Zusammensetzung (SQLAlchemy) |
| V6 Kryptografie | AES-256-GCM mit AAD für Geheimnisse, Schlüssel getrennt von der Datenbank |
| V7 Fehler/Logging | RFC-9457-Fehler ohne Interna, JSON-Logs ohne Geheimnisse, Audit-Log append-only |
| V8 Datenschutz | keine Passwörter von Zielsystemen; Berichte und Sicherungen nur für Berechtigte |
| V9 Kommunikation | HTTPS über Caddy mit interner CA; Quellen mit festgelegtem Zertifikat |
| V12 Dateien | nur serverseitig erzeugte Dateien, Pfadprüfung, kein Upload |
| V13 API | CSRF-Token, If-Match, keine Methoden außer den definierten |
| V14 Konfiguration | systemd-Härtung, eigene Benutzer für API und Worker, getrennte DB-Rollen |

## Abhängigkeiten

- pip-audit: keine bekannten Schwachstellen (17.12.2026).
- npm audit: 0 Schwachstellen (17.12.2026).
- In der Bedienungsrunde kamen keine neuen Abhängigkeiten hinzu.
- Neu: reportlab 4.5, pillow 13 (Backend), cytoscape 3, react-markdown 10, remark-gfm 4 (Frontend).

## Nicht überprüfbar in dieser Umgebung

- Installation, systemd-Härtung und Rechte von `/var/lib/nexora/reports` auf einem echten
  Debian-13-LXC (die Skripte sind mit Attrappen bzw. gegen PostgreSQL getestet).
- Home Assistant, OPNsense, Proxmox und Switches mit echten Geräten (getestet gegen
  nachgebildete APIs bzw. net-snmp).
- Verhalten von IDS/IPS im Netz des Betreibers bei einem Scan.
- Ein externer Penetrationstest wurde nicht durchgeführt.
