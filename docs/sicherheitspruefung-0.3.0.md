# Sicherheitsprüfung Nexora 0.3.0 (Phase 3)

Datum: 16.12.2026 · Umfang: Bestand (Assets, Schnittstellen, IP-Adressen, Netze,
Eigenschaften, Historie), Job-Engine (Queue, Worker, Scheduler), Installer,
Weboberfläche. Grundlage: OWASP ASVS 4.0.3 (V4, V5, V7, V8, V11, V13, V14).

## Bestätigte und behobene Befunde

| Nr. | Befund | Schwere | Maßnahme | Nachweis |
| --- | --- | --- | --- | --- |
| 1 | Nach dem Abmelden konnte die Oberfläche mit veralteten Daten angemeldet bleiben (`queryClient.clear()` trennte den aktiven Beobachter) | mittel | Benutzer gezielt zurücksetzen, danach übrige Daten verwerfen | Tests „meldet über die Kopfzeile ab“, „meldet beim Beenden der eigenen Sitzung ab“ |
| 2 | Optionale Textfelder mit explizitem `null` führten zu HTTP 500 (Längenprüfung auf `None`) | niedrig (Robustheit) | Längenprüfung nur für echte Texte | `test_update_versioning_and_locked_fields` |
| 3 | IP-Adressen mit Präfix (z. B. /24) wurden spezifischeren Netzen nicht zugeordnet | niedrig (fachlich) | Vergleich nur über die Host-Adresse | `test_interfaces_addresses_and_networks` |

## Geprüfte Schutzmaßnahmen

- Zugriffskontrolle: Rechtematrix um alle 26 neuen Endpunkte erweitert (anonym, Nur lesen, Admin).
- Eingaben: strikte Schemata (unbekannte Felder abgelehnt), Hostname nach RFC 1123, MAC-Format, VLAN 1–4094, MTU 68–65535, CIDR ohne Host-Bits, Gateway im Netz, Tags begrenzt, Eigenschaften höchstens 10 000 Zeichen.
- Suche: Platzhalter (`%`, `_`) werden maskiert; alle Abfragen parametrisiert.
- Optimistische Sperre (`If-Match`) mit Zeilensperre für Assets und Netze.
- Historie per Trigger unveränderlich; bleibt beim Löschen erhalten.
- Worker mit eigener Datenbankrolle ohne Schemarechte (geprüft: `CREATE TABLE` wird abgelehnt).
- Jobs: Parameter je Job-Art validiert; manuelle Starts nur für freigegebene Arten, nur Admin, mit Audit-Eintrag; Deduplizierung verhindert Mehrfachstarts.
- Nicht idempotente Jobs werden nach Ausfall nie automatisch wiederholt; Lease-Verlust beendet die Ausführung (Test `test_lease_loss_stops_job`).
- Fehlermeldungen und Protokolle von Jobs werden maskiert (Test mit `password=…`).
- Content Security Policy: Fortschrittsanzeige ohne Inline-Style (natives `<progress>`).
- Abhängigkeiten: pip-audit und npm audit ohne Befund.

## Potenzielle Risiken

- Fehlermeldungen von Jobs sind auch für Nur-lesen-Benutzer sichtbar und können interne Details (z. B. Pfade) enthalten. Geheimnisse werden maskiert.
- Während einer Aktualisierung per `install.sh` läuft die API kurz mit altem Code gegen das neue Schema (der Worker wird angehalten). Migrationen sind bisher rein additiv; ein geordnetes `update.sh` folgt in Phase 10.
- Alle angemeldeten Benutzer sehen den gesamten Bestand (gewollt; keine Mandanten).

## Nicht überprüfbar in dieser Umgebung

- Darstellung im echten Browser (kein Browser verfügbar); abgedeckt durch 29 Komponententests.
- `install.sh` mit systemd auf Debian 13 (Abnahme beim Nutzer). Die Einzelschritte (Benutzer, Rolle, Rechte, Migration, getrennter Worker) wurden manuell nachgestellt und geprüft.
