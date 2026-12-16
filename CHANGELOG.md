# Changelog

Alle relevanten Änderungen an Nexora. Versionierung nach Semantic Versioning.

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
