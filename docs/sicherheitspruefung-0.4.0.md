# Sicherheitsprüfung Nexora 0.4.0 (Phase 4: Discovery Proxmox VE / PBS)

Stand: 16.12.2026. Geprüft wurden die neuen Angriffsflächen: ausgehende Verbindungen zu Proxmox-Servern, gespeicherte API-Token, Verarbeitung fremder Daten und die neuen API-Endpunkte.

## Bedrohungsmodell

- Ein Angreifer im Netz schiebt sich als Proxmox-Server dazwischen (MITM) und will das API-Token abgreifen.
- Ein kompromittierter oder bösartiger Proxmox-/PBS-Server liefert manipulierte Antworten (übergroß, langsam, mit Steuerzeichen, Skript- oder Pfadinhalten).
- Ein angemeldeter Read-only-Benutzer versucht, Quellen zu ändern oder Abfragen auszulösen.
- Über die Prüffunktion („Zertifikat prüfen“) soll Nexora zu internen Diensten verbinden (SSRF).

## Ergebnisse

1. **Token-Abfluss bei MITM** – Schweregrad hoch. Status: **behoben (durch Konstruktion)**.
   Der eigene HTTPS-Client prüft den SHA-256-Fingerabdruck nach dem TLS-Handshake und *vor* dem ersten gesendeten Byte. Stimmt er nicht, wird abgebrochen und kein Token übertragen. Der Test `test_wrong_fingerprint_sends_no_token` prüft auf dem Testserver, dass keine Anfrage ankommt. Ebenso prüft `test_certificate_change_stops_without_sending_token` den gesamten Job.
   Die Abfrage wird ohne neuen Versuch beendet, und die Quelle zeigt den neuen Fingerabdruck zur Prüfung an. Im Modus „System-CAs“ prüft Nexora Kette und Hostname. Es gilt mindestens TLS 1.2.

2. **SSRF über Prüffunktion und Quellen-URL** – Schweregrad mittel. Status: **gemindert**.
   - Erlaubt ist nur `https://host[:port]`: ohne Pfad, Query, Zugangsdaten oder Fragment.
   - Der Host wird aufgelöst, und jede gefundene Adresse wird geprüft. Loopback, Link-Local (inkl. 169.254.169.254), Multicast, unspezifizierte und reservierte Adressen sowie IPv4-mapped-Varianten sind gesperrt.
   - Verbunden wird mit der geprüften IP-Adresse, nicht erneut über DNS. Das schützt vor DNS-Rebinding.
   - Der Client sendet nur GET auf Pfade unter `/api2/json/` und folgt keinen Weiterleitungen.
   - Die Prüffunktion sendet keine Zugangsdaten und ist nur für Admins erreichbar.
   - **Verbleibendes Risiko (akzeptiert):** Ein Admin kann private Adressen und Ports auf TLS-Dienste abtasten. Admins sind im Rollenmodell vertrauenswürdig. Eine Ratenbegrenzung für die Prüffunktion gibt es nicht.

3. **Header-Injection über Token-ID oder Geheimnis** – Schweregrad mittel. Status: **behoben**.
   Die Token-ID muss dem Format `benutzer@realm!name` entsprechen. Das Geheimnis darf nur `[A-Za-z0-9-]` enthalten. Damit sind CR/LF im Authorization-Header ausgeschlossen. Getestet in `test_source_validation`.

4. **Pfad-Injection über Daten des Servers** – Schweregrad mittel. Status: **behoben**.
   - Knotennamen werden vor der Verwendung im URL-Pfad gegen `^[A-Za-z0-9][A-Za-z0-9._-]{0,62}$` geprüft. VMIDs werden als Ganzzahl geprüft.
   - Datastore-Namen werden per Regex geprüft und URL-kodiert. Namespace und Parameter werden kodiert (`test_query_parameters_are_encoded`).

5. **Ressourcenerschöpfung durch den Server** – Schweregrad mittel. Status: **behoben**.
   - Je Anfrage gelten ein Zeitlimit (Standard 20 s) und eine Größengrenze (Standard 16 MiB). Beides gilt auch für chunked-Antworten.
   - Header sind auf 64 KiB begrenzt.
   - Getestet: `test_response_size_limit` und `test_timeout`.

6. **XSS über Namen und Texte aus Proxmox** – Schweregrad mittel. Status: **nicht ausnutzbar**.
   - Alle Werte werden von React als Text ausgegeben. Es gibt kein `dangerouslySetInnerHTML`, und die CSP bleibt strikt.
   - Längen werden gekürzt: Name 100, Beschreibung 200. Schnittstellennamen werden geprüft; ungültige fallen auf `netN` zurück.

7. **Speicherung der Token** – Status: **umgesetzt**.
   - Gespeichert wird mit AES-256-GCM und den Zusatzdaten `ID|Zweck`. Der Klartext erscheint nie in API-Antworten, im Audit-Log (geprüft) oder im Job-Protokoll.
   - Beim Wechsel des Geheimnisses wird das alte gelöscht.
   - Der Worker liest den Master-Schlüssel über die Gruppe `nexora-secrets` (0440), wie schon die API.

8. **Zugriffskontrolle** – Status: **geprüft**.
   - Lesen dürfen beide Rollen.
   - Anlegen, Ändern, Löschen, Prüfen, Starten, Übernehmen, Zuordnen und Ignorieren sind nur für Admins erlaubt. Getestet in `test_permissions` (403 für Read-only).
   - Für Änderungen gilt die Versionsprüfung per If-Match (412 bei veralteter Version). CSRF schützt die bestehende Middleware.

9. **Datenintegrität bei parallelen Läufen** – Status: **umgesetzt**.
   - Abgleiche laufen über eine Advisory-Sperre nacheinander. Je Quelle ist höchstens ein Lauf aktiv; manuelle und geplante Läufe nutzen denselben Duplikatschlüssel.
   - Ein Fundschlüssel lässt sich nur einem Asset zuordnen (eindeutige Identität).

10. **Unvollständige Daten führen zu falschen Markierungen** – Status: **behoben**.
    - Ein Lauf, der Teile nicht lesen konnte (Knoten offline, Liste nicht lesbar), markiert nichts als „nicht mehr gesehen“ und setzt keinen leeren Sicherungsstand.
    - Gelöscht wird nie automatisch.

11. **Fehler in der Job-Queue (gefunden bei dieser Prüfung)** – Status: **behoben**.
    `ON CONFLICT` mit gebundenen Parametern fand den partiellen Index nicht mehr, sobald PostgreSQL für die Anweisung einen generischen Plan verwendete (ab der sechsten Ausführung). Das führte zu HTTP 500. Ein Regressionstest liegt vor (`test_dedupe_survives_generic_plan`). Er schlägt ohne die Korrektur fehl.

## Abhängigkeiten

- `pip-audit`: keine bekannten Schwachstellen.
- `npm audit`: 0 Schwachstellen.
- Neue Laufzeitabhängigkeiten: keine. Der HTTPS-Client nutzt nur die Standardbibliothek und `cryptography`.

## Nicht überprüfbar in dieser Umgebung

- Verhalten gegen echte Proxmox-VE-9- und PBS-4-Server. Getestet wurde gegen einen nachgebildeten Server mit echtem TLS. Antwortformate und Rechte (insbesondere `VM.GuestAgent.Audit`) sind auf dem Zielsystem abzunehmen.
- Installation und Betrieb unter systemd auf Debian 13.
