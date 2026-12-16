# Sicherheitsprüfung Nexora 0.2.0 (Phase 2)

Datum: 16.12.2026 · Umfang: Anmeldung, Sitzungen, CSRF, TOTP, Benutzerverwaltung,
Audit-Log, Secret-Speicher, Installer. Grundlage: OWASP ASVS 4.0.3 (Kapitel V2, V3,
V4, V6, V7, V8, V13), OWASP Cheat Sheets (Authentication, Session Management, CSRF,
Password Storage).

## Bestätigte und behobene Befunde

| Nr. | Befund | Schwere | Maßnahme | Nachweis |
| --- | --- | --- | --- | --- |
| 1 | `cryptography` 49.0.0 mit bekannter Schwachstelle (PYSEC-2026-3552) | mittel | Update auf 50.0.2 | pip-audit ohne Befund |
| 2 | Wettlauf beim Schutz des letzten Admins: zwei Admins hätten sich gleichzeitig herabstufen können | mittel | Transaktionsweite Advisory-Sperre vor der Prüfung | Test `test_concurrent_demotion_keeps_one_admin` |
| 3 | Versionsnummer stieg bei jeder Anmeldung; Admin-Änderungen scheiterten dadurch unnötig | niedrig (Bedienung) | Version nur bei Verwaltungsänderungen erhöht, Zeilensperre beim Ändern | Test `test_login_does_not_change_version` |
| 4 | Benutzername wurde vor der Kleinschreibung gegen das Muster geprüft | niedrig | Normalisierung vor der Prüfung | Test `test_create_user_returns_temporary_password` |

## Geprüfte Schutzmaßnahmen (mit Tests)

- Passwortspeicherung: Argon2id (64 MiB, t=3, p=4), automatische Erneuerung schwächerer Hashes.
- Keine Benutzer-Enumeration: identische Fehlermeldung, Dummy-Hash für unbekannte und gesperrte Konten.
- Kontosperre nach 10 Fehlversuchen (15 min), auch für falsche TOTP- und Wiederherstellungscodes.
- Ratenbegrenzung je Client-IP (Standard 30 Versuche / 5 min); Caddy setzt X-Forwarded-For, nur 127.0.0.1 ist vertrauenswürdig.
- Sitzungen: 256-Bit-Token, nur als SHA-256-Hash gespeichert; Leerlauf 30 min, Höchstdauer 12 h; neue Sitzung bei Anmeldung, zweitem Faktor und Passwortwechsel (Session Fixation).
- Cookies: `__Host-`-Präfix, `Secure`, `SameSite=Strict`, Session-Cookie `HttpOnly`.
- CSRF: Token je Sitzung (Double Submit, serverseitig als Hash geprüft) für alle schreibenden Anfragen; zusätzlich Origin-Prüfung, `Sec-Fetch-Site`, nur `application/json`, Größenlimit 1 MiB, keine Anfragen ohne Content-Length.
- Zugriffskontrolle: Rechtematrix-Test für jeden Endpunkt mit anonym, Nur lesen und Admin.
- TOTP: Secret AES-256-GCM-verschlüsselt (an Datensatz-ID gebunden), Codes nicht wiederverwendbar, Fenster ±30 s.
- Audit-Log: per Trigger unveränderlich (UPDATE, DELETE, TRUNCATE), enthält keine Passwörter, Codes oder Secrets (Test).
- Fehler: keine Stacktraces, keine Eingabewerte in Validierungsfehlern; Logs maskieren Passwörter und Tokens.
- Ende-zu-Ende-Lauf über Caddy/HTTPS mit echter Datenbank: Startpasswort, Pflichtwechsel, TOTP, Rollen, CSRF, Herkunft (17 Prüfungen bestanden).

## Potenzielle Risiken (bewusst akzeptiert oder offen)

- TOTP ist optional (Entscheidung vom 16.12.2026). Ein Admin ohne zweiten Faktor ist nur durch das Passwort geschützt. Das Dashboard weist darauf hin.
- Die Ratenbegrenzung liegt im Speicher und beginnt nach einem Neustart neu. Die Kontosperre liegt dauerhaft in der Datenbank.
- Wiederherstellungscodes (ca. 59 Bit) sind mit SHA-256 ohne Schlüssel gespeichert. Ein Angreifer mit Datenbankkopie müsste sie offline erraten; aufwendig, aber nicht ausgeschlossen. Verbesserung möglich: HMAC mit dem Master-Schlüssel.
- Die Liste häufiger Passwörter ist eine kompakte Auswahl, keine vollständige Leak-Datenbank.
- Der Master-Schlüssel liegt im selben LXC wie die Datenbank; er schützt Backups, nicht einen kompromittierten LXC.

## Nicht überprüfbar in dieser Umgebung

- Darstellung der Weboberfläche in einem echten Browser (kein Browser verfügbar); abgedeckt durch Komponententests.
- Vollständiger Lauf von `install.sh` auf Debian 13 mit systemd (Abnahme beim Nutzer).
