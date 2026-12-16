# Changelog

Alle relevanten Änderungen an Nexora. Versionierung nach Semantic Versioning.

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
