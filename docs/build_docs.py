"""Erzeugt docs/Nexora-Dokumentation.pdf.

Aufruf (aus dem Repository):  cd backend && uv run python ../docs/build_docs.py

API-Übersicht und Datenmodell werden aus dem Code erzeugt, das Changelog aus CHANGELOG.md;
so bleibt die Dokumentation mit dem Stand der Software deckungsgleich.
"""

from __future__ import annotations

import re
import sys
from datetime import date
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.platypus import (
    PageBreak,
    Paragraph,
    Preformatted,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)
from reportlab.platypus.tableofcontents import TableOfContents

from nexora import __version__
from nexora.api.app import create_app
from nexora.core.config import Settings
from nexora.db.base import Base
from nexora.reports.pdf import BOLD, FONT

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "docs" / "Nexora-Dokumentation.pdf"
ACCENT = colors.HexColor("#0369a1")
GRID = colors.HexColor("#cbd5e1")

base = ParagraphStyle("b", fontName=FONT, fontSize=9.5, leading=13.5, spaceAfter=4)
S = {
    "body": base,
    "small": ParagraphStyle("s", parent=base, fontSize=8, leading=10.5),
    "cell": ParagraphStyle("c", parent=base, fontSize=8, leading=10, spaceAfter=0),
    "cellb": ParagraphStyle("cb", parent=base, fontName=BOLD, fontSize=8, leading=10, spaceAfter=0),
    "h1": ParagraphStyle("h1", parent=base, fontName=BOLD, fontSize=16, leading=20, spaceBefore=4,
                         spaceAfter=10, textColor=ACCENT),
    "h2": ParagraphStyle("h2", parent=base, fontName=BOLD, fontSize=11.5, leading=15,
                         spaceBefore=8, spaceAfter=4),
    "bullet": ParagraphStyle("bl", parent=base, leftIndent=12, bulletIndent=2, spaceAfter=2),
    "code": ParagraphStyle("code", fontName="Courier", fontSize=7.8, leading=9.6,
                           backColor=colors.HexColor("#f1f5f9"), leftIndent=4, rightIndent=4,
                           spaceBefore=3, spaceAfter=6, borderPadding=4),
    "title": ParagraphStyle("t", parent=base, fontName=BOLD, fontSize=30, leading=36),
    "sub": ParagraphStyle("st", parent=base, fontSize=13, leading=18,
                          textColor=colors.HexColor("#475569")),
    "toc1": ParagraphStyle("toc1", parent=base, fontSize=10, leftIndent=0, spaceAfter=1),
}


class Doc(SimpleDocTemplate):
    def afterFlowable(self, flowable: Any) -> None:  # noqa: N802 - ReportLab-API
        if isinstance(flowable, Paragraph) and flowable.style.name == "h1":
            self.notify("TOCEntry", (0, flowable.getPlainText(), self.page))


def md(text: str) -> str:
    """Kleine Auszeichnung für Fließtext: **fett**, `code`."""
    out = escape(text)
    out = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", out)
    return re.sub(r"`([^`]+)`", r'<font face="Courier">\1</font>', out)


flow: list[Any] = []


def h1(text: str) -> None:
    flow.append(PageBreak())
    flow.append(Paragraph(escape(text), S["h1"]))


def h2(text: str) -> None:
    flow.append(Paragraph(escape(text), S["h2"]))


def p(text: str) -> None:
    flow.append(Paragraph(md(text), S["body"]))


def bullets(items: list[str]) -> None:
    for item in items:
        flow.append(Paragraph(md(item), S["bullet"], bulletText="•"))


def code(text: str) -> None:
    flow.append(Preformatted(text.strip("\n"), S["code"]))


def table(rows: list[list[str]], widths: list[float]) -> None:
    data = [[Paragraph(md(c), S["cellb" if i == 0 else "cell"]) for c in row]
            for i, row in enumerate(rows)]
    t = Table(data, colWidths=[w * mm for w in widths], repeatRows=1)
    t.setStyle(TableStyle([
        ("GRID", (0, 0), (-1, -1), 0.4, GRID),
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#e2e8f0")),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
    ]))
    flow.append(t)
    flow.append(Spacer(1, 3 * mm))


# ====================================================================== Inhalt
# Testergebnisse dieses Standes (Läufe vom Erstellungstag, siehe Abschnitt 15)
RESULTS = {
    "backend": "435 Tests bestanden, Abdeckung 92 %",
    "frontend": "70 Tests bestanden",
    "install": "18 Tests bestanden",
    "backup": "24 Tests bestanden",
    "update": "13 Tests bestanden",
}


def build() -> None:
    flow.extend([
        Spacer(1, 55 * mm),
        Paragraph("Nexora", S["title"]),
        Spacer(1, 4 * mm),
        Paragraph("Selbst gehostete Dokumentationsplattform für das Homelab", S["sub"]),
        Spacer(1, 10 * mm),
        Paragraph(f"Technische Dokumentation · Version {__version__}", S["sub"]),
        Paragraph(f"Stand: {date.today():%d.%m.%Y}", S["sub"]),
        Spacer(1, 50 * mm),
        Paragraph("", S["small"]),
        PageBreak(),
        Paragraph("Inhalt", S["h2"]),
    ])
    toc = TableOfContents()
    toc.levelStyles = [S["toc1"]]
    flow.append(toc)

    # 2 ---------------------------------------------------------------
    h1("2 Projektbeschreibung und Zielsetzung")
    p("Nexora dokumentiert ein Homelab weitgehend automatisch. Vorbild für den Funktionsumfang "
      "ist IT Glue; Nexora ist jedoch eine eigenständige, selbst gehostete Software ohne "
      "Verbindung zu IT Glue. Ziel der Version 1.0 ist eine vollständige, aktuelle und "
      "nachvollziehbare Dokumentation: Was läuft wo, wie hängt es zusammen, wie ist es "
      "gesichert und wo finden sich die Zugänge.")
    p("In einer späteren Ausbaustufe (2.x) soll Nexora auch Wartung und Updates steuern "
      "(Patch-Management mit Freigabe, Backup-Gate und Neustart-Steuerung). Die Architektur "
      "ist darauf vorbereitet (Job-Engine, Paketbestand je Asset, SSH-Zugang), die Funktionen "
      "selbst sind nicht Bestandteil von 1.0.")
    h2("Leitlinien")
    bullets([
        "Nur lesender Zugriff auf alle Quellen; Nexora ändert an den Zielsystemen nichts.",
        "Neue Funde werden erst nach Freigabe übernommen (optional automatisch je Quelle).",
        "Von Hand gepflegte Werte haben Vorrang und werden von der Discovery nicht überschrieben.",
        "Keine Passwörter von Zielsystemen in Nexora; nur verschlüsselte API-Tokens und "
        "Schlüssel, die Nexora selbst zum Lesen braucht.",
        "Einfacher Betrieb: ein Debian-13-LXC, systemd, PostgreSQL, Caddy.",
    ])

    # 3 ---------------------------------------------------------------
    h1("3 Funktionsübersicht")
    table([
        ["Bereich", "Funktionen"],
        ["Inventar", "Assets (15 Typen) mit Hierarchie, Schnittstellen, IP-Adressen, Netze/VLANs, "
                     "Eigenschaften, Änderungshistorie, gesperrte Felder"],
        ["Discovery Proxmox VE", "Knoten, VMs, LXC, Ressourcen, Netzwerk, Gateway/DNS, Zuordnung der Gäste"],
        ["Discovery PBS", "Datastores, Sicherungsstand je Gast (Anzahl, letzte Sicherung, Verify)"],
        ["Discovery OPNsense", "Schnittstellen, VLANs, Netze (automatisch), DHCP-Leases, ARP"],
        ["Discovery Home Assistant", "Version, Integrationen, Bereiche, Geräte, Entitäten (ein Asset)"],
        ["SSH (Debian)", "Betriebssystem, Pakete und Updates, Dienste, Ports, Docker, Netzwerk"],
        ["SNMP v1/v2c/v3", "Systemdaten, Ports, VLANs, MAC-Tabellen, LLDP-Nachbarn"],
        ["Netzwerkscan", "TCP-Scan privater Netze bis /22, Treffer als Netzwerk-Clients"],
        ["Netzwerk-Clients", "Unbekannte Geräte aus DHCP, ARP und Scan; Übernahme als Asset"],
        ["Topologie", "Interaktive Karte aus Host/Gast, LLDP, MAC-Tabelle, Netzen, manuellen Kanten"],
        ["Dokumentation", "Markdown je Asset, Dienstverzeichnis, Zugangsreferenzen ohne Passwörter"],
        ["Hinweise", "PBS auf dem gesicherten Host, Sicherungen, Dienste, Sicherheitsupdates"],
        ["Berichte", "PDF-Gesamtbericht (auch wöchentlich) und Bericht je Asset, Aufbewahrung"],
        ["Verwaltung", "Benutzer (Admin, Read-only), TOTP, Sitzungen, Audit-Log, Jobs"],
        ["Betrieb", "Installer, Update mit Rollback, Sicherung und Wiederherstellung"],
    ], [42, 128])

    # 4 ---------------------------------------------------------------
    h1("4 Systemanforderungen")
    table([
        ["Komponente", "Anforderung"],
        ["Betriebssystem", "Debian 13 (Trixie), amd64; empfohlen als unprivilegierter LXC auf Proxmox VE"],
        ["Ressourcen", "2 vCPU, 2 GiB RAM, 8 GiB Speicher (mind. 1 GiB frei bei Installation)"],
        ["Pakete (vom Installer)", "postgresql, python3, python3-venv, caddy, curl, ca-certificates, fonts-dejavu-core"],
        ["Netz", "Feste IP oder DNS-Name; Zugriff auf Quellen (8006, 8007, 443, 8123, 22, UDP 161)"],
        ["Browser", "aktuelle Version von Firefox, Chrome/Edge oder Safari"],
        ["Clients", "Root-Zertifikat der internen CA (/etc/nexora/ca-root.crt) importieren"],
    ], [42, 128])

    # 5 ---------------------------------------------------------------
    h1("5 Verwendete Technologien")
    table([
        ["Schicht", "Technologie", "Begründung"],
        ["Backend", "Python 3.13, FastAPI, Pydantic v2, SQLAlchemy 2 (async), asyncpg, Alembic",
         "verbreitet, typisiert, gute Async-Unterstützung für viele parallele Abfragen"],
        ["Datenbank", "PostgreSQL (Debian-Paket)", "JSONB, INET/CIDR/MACADDR, Advisory Locks, SKIP LOCKED"],
        ["Discovery", "eigener HTTPS-Client, asyncssh, pysnmp 7", "Zertifikat-Pinning vor dem Senden von Tokens"],
        ["PDF", "ReportLab 4", "reine Python-Bibliothek, keine Browser-Abhängigkeit"],
        ["Frontend", "React 19, TypeScript, Vite 6, Tailwind 4, TanStack Query 5, react-router 7",
         "strikte CSP ohne Inline-Code möglich"],
        ["Topologie", "Cytoscape.js", "erprobte Graph-Darstellung, wird erst bei Bedarf geladen"],
        ["Markdown", "react-markdown, remark-gfm", "kein rohes HTML, kein dangerouslySetInnerHTML"],
        ["Webserver", "Caddy mit interner CA", "automatische Zertifikate, einfache Konfiguration"],
        ["Betrieb", "systemd mit Härtung", "kein Container-Runtime nötig"],
    ], [24, 70, 76])

    # 6 ---------------------------------------------------------------
    h1("6 Softwarearchitektur")
    code("""
 Browser ──HTTPS──> Caddy (TLS, CSP, statische SPA)
                      │  /api/*
                      v
               nexora-api (FastAPI, 127.0.0.1:8100) ──┐
                                                      │ PostgreSQL (Unix-Socket, Peer-Auth)
               nexora-worker (Jobs, Zeitpläne) ───────┘
                      │
     Proxmox VE/PBS ─ OPNsense ─ Home Assistant ─ SSH-Ziele ─ SNMP-Geräte ─ Netzwerkscan
""")
    bullets([
        "**API** (Benutzer nexora-api): Anmeldung, Rechteprüfung, CRUD, startet Jobs. "
        "Führt selbst keine langen Abfragen aus.",
        "**Worker** (Benutzer nexora-worker, eigene DB-Rolle ohne Schemarechte): holt Jobs "
        "per `FOR UPDATE SKIP LOCKED` mit Lease, führt Discovery, SSH, SNMP, Scan, Berichte "
        "und Wartung aus; Zeitpläne in der Tabelle job_schedule.",
        "**Abgleich (Reconciler)**: neutrale Beobachtungen aller Quellen werden über externe "
        "Schlüssel und Identitäten (MAC, Seriennummer) Assets zugeordnet. Neue Funde gehen in "
        "die Freigabe, gesperrte Felder bleiben unberührt, Änderungen landen in der Historie. "
        "Ein Advisory Lock serialisiert Abgleiche.",
        "**Geheimnisse**: AES-256-GCM mit Zweckbindung (AAD); Master-Schlüssel als Datei "
        "(0440 root:nexora-secrets) getrennt von der Datenbank.",
        "**Frontend**: Single-Page-App; Daten über TanStack Query, Schreibzugriffe mit "
        "CSRF-Token und If-Match-Version.",
    ])

    # 7 ---------------------------------------------------------------
    h1("7 Projekt- und Verzeichnisstruktur")
    code("""
backend/nexora/
  api/          FastAPI-App, Routen (routes/), Schemas, Abhängigkeiten, Cookies
  core/         Konfiguration, Fehler (RFC 9457), Logging, Middleware, Uhr
  db/           Modelle (models/), Sitzung, Migrationen-Steuerung
  migrations/   Alembic-Revisionen 0001 … 0010
  discovery/    HTTPS-Client, Proxmox VE, PBS, OPNsense, Home Assistant, Abgleich
  ssh/ snmp/    Collector für SSH und SNMP (inkl. nexora-helper, Setup-Skript)
  scan/         Netzwerkscan
  reports/      Datensammlung und PDF-Erzeugung
  jobs/         Job-Engine, Worker, Zeitpläne, Job-Handler
  services/     Fachlogik (Assets, Netze, Discovery, Doku, Topologie, Berichte …)
  security/     Passwörter (Argon2id), TOTP, SecretBox
  cli.py        nexora-manage
backend/tests/  pytest (Unit, Integration gegen PostgreSQL, Nachbildungen der Quellen)
frontend/src/   api/, auth/, components/, pages/ (+ *.test.tsx)
deploy/         install.sh, update.sh, backup.sh, restore.sh, build-release.sh,
                systemd/, caddy/, config/, tests/
docs/           Sicherheitsprüfungen, diese Dokumentation (build_docs.py)
""")
    h2("Auf dem Zielsystem")
    table([
        ["Pfad", "Inhalt"],
        ["/opt/nexora/releases/<version>-<zeit>", "installierte Versionen (aktuelle + zwei vorherige)"],
        ["/opt/nexora/current", "Symlink auf die aktive Version"],
        ["/etc/nexora/nexora.toml", "Konfiguration (keine Geheimnisse)"],
        ["/etc/nexora/secrets/master.key", "Master-Schlüssel (0440 root:nexora-secrets)"],
        ["/var/lib/nexora/reports", "PDF-Berichte (Worker schreibt, API liest)"],
        ["/var/backups/nexora", "Sicherungen (0700 root)"],
        ["/usr/local/sbin/nexora-manage, nexora-backup, nexora-restore", "Verwaltungsbefehle"],
    ], [75, 95])

    # 8 ---------------------------------------------------------------
    h1("8 Datenbankmodell und Datenstrukturen")
    p("PostgreSQL-Schema in `public`, verwaltet durch Alembic (aktuelle Revision "
      "`0010_reports`). Die folgende Übersicht ist aus den SQLAlchemy-Modellen erzeugt.")
    rows = [["Tabelle", "Spalten (Auswahl: Schlüssel und Pflichtfelder fett)"]]
    for name, tbl in sorted(Base.metadata.tables.items()):
        cols = []
        for col in tbl.columns:
            label = col.name
            if col.primary_key:
                label = f"**{label}** (PK)"
            elif col.foreign_keys:
                target = next(iter(col.foreign_keys)).column.table.name
                label = f"{label} → {target}"
            elif not col.nullable:
                label = f"**{label}**"
            cols.append(label)
        rows.append([name, ", ".join(cols)])
    table(rows, [38, 132])
    h2("Wichtige Beziehungen")
    bullets([
        "asset.parent_id bildet die Hierarchie (Proxmox-Host → Gäste, Switch → Geräte).",
        "interface → asset, ip_address → interface und optional network.",
        "asset_identity ordnet externe Schlüssel und MACs einem Asset zu (Grundlage des Abgleichs).",
        "asset_fact speichert Eigenschaften als JSONB mit Herkunft; change_event die Historie.",
        "interface_link: LLDP-Nachbarn und MAC-Tabellen-Einträge je Port; topology_edge: manuelle Kanten.",
        "secret: verschlüsselte Geheimnisse; Quellen, SSH-Identität und SNMP-Profile verweisen darauf.",
        "job, job_log, job_schedule: Job-Engine; audit_event: append-only (Trigger verhindert Änderungen).",
    ])

    # 9 ---------------------------------------------------------------
    h1("9 API- und Schnittstellendokumentation")
    p("Basis-URL `https://<nexora>/api/v1`. Antworten in JSON, Fehler als "
      "`application/problem+json` (RFC 9457) mit Feld `code`. Schreibende Anfragen benötigen "
      "das Sitzungscookie, den Header `X-CSRF-Token` (Wert aus dem Cookie `__Host-nexora_csrf`) "
      "und bei Änderungen `If-Match: \"<version>\"`. Die OpenAPI-Beschreibung ist im "
      "Entwicklungsmodus unter `/api/v1/docs` abrufbar.")
    import tempfile

    from nexora.security.secretbox import generate_master_key

    key = Path(tempfile.mkdtemp()) / "master.key"
    key.write_text(generate_master_key(), encoding="ascii")
    key.chmod(0o400)
    settings = Settings.model_validate(
        {"environment": "development", "security": {"master_key_file": str(key)}}
    )
    app = create_app(settings)
    route_rows = [["Methode", "Pfad", "Funktion (OpenAPI)"]]
    for path, operations in sorted(app.openapi()["paths"].items()):
        for method, operation in operations.items():
            if method == "head":
                continue
            route_rows.append(
                [method.upper(), path.removeprefix("/api/v1"), operation.get("summary", "")]
            )
    table(route_rows, [22, 88, 60])
    h2("Externe Schnittstellen (nur lesend)")
    table([
        ["System", "Zugriff"],
        ["Proxmox VE / PBS", "REST-API mit API-Token (Rolle PVEAuditor bzw. Audit), Zertifikat festgelegt"],
        ["OPNsense", "REST-API mit Key/Secret, nur lesende Rechte"],
        ["Home Assistant", "REST-API mit Long-Lived Access Token; GET /api/config, /api/states, POST /api/template (feste Vorlage)"],
        ["Debian per SSH", "Konto nexora-ro mit eingeschränktem Schlüssel, feste Befehle, sudo nur für nexora-helper inventory"],
        ["SNMP", "GET/GETNEXT/GETBULK; IF-MIB, IP-MIB, BRIDGE/Q-BRIDGE-MIB, LLDP-MIB"],
        ["Netzwerkscan", "TCP-Verbindungsaufbau, /proc/net/arp, Reverse-DNS"],
    ], [38, 132])

    # 10 --------------------------------------------------------------
    h1("10 Installationsanleitung")
    p("Release-Archiv `nexora-1.0.0.zip` auf den Debian-13-LXC kopieren und installieren:")
    code("""
apt install unzip
unzip nexora-1.0.0.zip && cd nexora-1.0.0
sha256sum -c SHA256SUMS
sudo ./install.sh
""")
    p("Das Skript fragt Hostname und IP-Adresse ab (Enter übernimmt den Vorschlag). Es "
      "installiert die Pakete, legt Benutzer, Datenbank, Master-Schlüssel und Konfiguration an, "
      "führt die Migrationen aus, richtet systemd-Dienste und Caddy ein und gibt am Ende die "
      "Adresse, das Root-Zertifikat und das Startpasswort des Benutzers `admin` aus.")
    bullets([
        "Root-Zertifikat `/etc/nexora/ca-root.crt` auf den Clients als vertrauenswürdige CA importieren.",
        "Master-Schlüssel sichern: `sudo nexora-backup --export-key /root/nexora-master.key`, "
        "Datei im Passwortmanager ablegen und danach löschen.",
        "Optional tägliche Sicherung: `sudo systemctl enable --now nexora-backup.timer`.",
        "Für automatisierte Läufe: `--yes`, `--hostname`, `--address`, `--no-address`.",
    ])
    h2("Aktualisierung")
    code("""
unzip nexora-<neu>.zip && cd nexora-<neu>
sudo ./update.sh
""")
    p("update.sh sichert vorher, installiert, prüft API, Version und Worker und setzt bei einem "
      "Fehler automatisch auf die vorherige Version samt Datenbankstand zurück.")

    # 11 --------------------------------------------------------------
    h1("11 Konfigurationsanleitung")
    p("Datei `/etc/nexora/nexora.toml`. Jeder Wert lässt sich per Umgebungsvariable "
      "überschreiben (`NEXORA_<ABSCHNITT>__<SCHLÜSSEL>`). Nach Änderungen: "
      "`sudo systemctl restart nexora-api nexora-worker`; prüfen mit `sudo nexora-manage check-config`.")
    table([
        ["Abschnitt", "Schlüssel (Standard)", "Bedeutung"],
        ["database", "url, pool_size (5), max_overflow (5)", "Verbindung über Unix-Socket"],
        ["api", "host (127.0.0.1), port (8100)", "nur lokal, Zugriff über Caddy"],
        ["security", "master_key_file, session_idle_minutes (30), session_absolute_hours (12), login_max_failures (10), lockout_minutes (15)", "Sitzungen und Sperre"],
        ["jobs", "poll_interval_seconds (2), lease_seconds (60), retention_days", "Job-Engine"],
        ["discovery", "request_timeout_seconds (20), max_response_bytes (16 MiB)", "API-Quellen"],
        ["ssh", "connect_timeout_seconds (15), command_timeout_seconds (120), max_output_bytes", "SSH-Collector"],
        ["snmp", "timeout_seconds (3), retries (1)", "SNMP"],
        ["scan", "port_timeout_seconds (0,8), concurrency (256)", "Netzwerkscan"],
        ["reports", "directory (/var/lib/nexora/reports), retention_days (90, 0 = nie)", "PDF-Berichte"],
        ["logging", "level (INFO), format (json)", "Ausgabe ins Journal"],
    ], [24, 88, 58])
    h2("Quellen einrichten")
    bullets([
        "**Proxmox VE/PBS**: Discovery › Quellen › Neu; Token-Befehle stehen im Formular; "
        "Zertifikat prüfen und Fingerabdruck bestätigen.",
        "**OPNsense**: Benutzer mit lesenden Rechten und API-Schlüssel anlegen.",
        "**Home Assistant**: Langlebiges Zugangstoken (Admin für Bereiche/Geräte); HTTP nur mit Warnung.",
        "**SSH**: Discovery › SSH; Setup-Skript je Ziel ausführen, Hostkey bestätigen.",
        "**SNMP**: Profil (v3 empfohlen) anlegen, Geräte per IP hinzufügen; Diagnose mit "
        "`sudo nexora-manage snmp-test <IP> --community <Wert>`.",
    ])

    # 12 --------------------------------------------------------------
    h1("12 Bedienungsanleitung")
    table([
        ["Menü", "Inhalt"],
        ["Übersicht", "Kennzahlen, Hinweise (kritisch/Warnung), offene Freigaben, unbekannte Geräte"],
        ["Inventar › Assets", "Liste mit Filtern; Detail mit Reitern Übersicht, Dokumentation, "
                              "Dienste & Zugänge, System, Schnittstellen, Eigenschaften, Historie; "
                              "Knopf „PDF-Bericht“"],
        ["Inventar › Netze", "Netze/VLANs mit Adressbelegung"],
        ["Inventar › Topologie", "Karte (Klick öffnet Asset), Filter nach Verbindungsart, VLAN, Typ; "
                                 "Listenansicht; manuelle Verbindungen"],
        ["Inventar › Dienste / Zugänge", "Gesamtlisten über alle Assets"],
        ["Discovery › Quellen / Freigabe", "Quellen verwalten und abfragen; Funde übernehmen, zuordnen, ignorieren"],
        ["Discovery › Clients", "Geräte aus DHCP, ARP und Scan; als Asset übernehmen"],
        ["Discovery › Scan", "Netzbereich und Ports wählen, Scan starten (Fortschritt unter Jobs)"],
        ["Discovery › SSH / SNMP", "Zugänge je Asset, Profile, Zeitpläne"],
        ["Verwaltung › Berichte", "PDF erstellen, herunterladen, löschen"],
        ["Verwaltung › Jobs", "laufende und abgeschlossene Jobs mit Protokoll, Zeitpläne"],
        ["Verwaltung › Benutzer / Audit-Log", "nur Admins"],
        ["Mein Konto (Kopfzeile)", "Passwort, Zwei-Faktor, Sitzungen"],
    ], [45, 125])
    h2("Typische Abläufe")
    bullets([
        "**Erstinventur**: Proxmox-Quelle anlegen → Freigabe › alle übernehmen → PBS und OPNsense "
        "ergänzen → SSH für Hosts einschalten → SNMP für Switches → Scan für den Rest.",
        "**Gerät dokumentieren**: Asset öffnen → Dokumentation bearbeiten (Markdown) → Dienste "
        "und Zugänge (Ablageort im Passwortmanager) eintragen.",
        "**Abnahme/Übergabe**: Verwaltung › Berichte › Gesamtbericht erstellen und herunterladen.",
    ])

    # 13 --------------------------------------------------------------
    h1("13 Benutzer- und Rechteverwaltung")
    table([
        ["Rolle", "Rechte"],
        ["Admin", "alles: Assets und Netze ändern, Quellen, SSH, SNMP, Scans, Berichte erstellen/"
                  "löschen, Dokumentation, Benutzer, Audit-Log"],
        ["Read-only", "alles lesen inkl. Dokumentation, Zugangsverweise und Berichte (Download); "
                      "keine Änderungen, keine Scans, kein Audit-Log, keine Benutzerverwaltung"],
    ], [30, 140])
    bullets([
        "Lokale Benutzer mit Argon2id-Passwörtern; Startpasswort muss bei der ersten Anmeldung "
        "geändert werden.",
        "Zwei-Faktor-Anmeldung (TOTP) optional je Benutzer, mit Wiederherstellungscodes.",
        "Sperre nach 10 Fehlversuchen für 15 Minuten; Sitzungen laufen nach 30 Minuten "
        "Inaktivität bzw. 12 Stunden ab und lassen sich einzeln beenden.",
        "Notfallzugang: `sudo nexora-manage reset-password admin --disable-totp`.",
    ])

    # 14 --------------------------------------------------------------
    h1("14 Sicherheitskonzept und Sicherheitsprüfungen")
    bullets([
        "Transport: HTTPS über Caddy (interne CA, HSTS); API nur auf 127.0.0.1.",
        "Header: strikte CSP ohne Inline-Skripte/-Styles, X-Frame-Options DENY, nosniff, "
        "Referrer-Policy no-referrer, Permissions-Policy.",
        "Sitzungen: `__Host-`-Cookies, Secure, SameSite=Strict, Sitzungscookie HttpOnly; "
        "CSRF-Token im Header; If-Match gegen verlorene Änderungen.",
        "Rechte: serverseitig je Endpunkt (Admin/Read-only); Tests decken alle Endpunkte ab.",
        "Geheimnisse: AES-256-GCM mit AAD, Master-Schlüssel getrennt, nie in API-Antworten, "
        "Logs oder Audit-Log; nicht in Sicherungsarchiven.",
        "Quellen: Fingerabdruck wird vor dem Senden des Tokens geprüft; Adressprüfung gegen "
        "Loopback, Link-Local, Multicast; Größen- und Zeitlimits.",
        "Ausgaben: Markdown ohne HTML/Bilder, Links nur http(s); PDF-Texte maskiert.",
        "Dateien: Berichte nur im Berichtsverzeichnis, geprüfte Dateinamen; Wiederherstellung "
        "lehnt Archive mit Links oder unsicheren Pfaden ab.",
        "Betrieb: getrennte Systembenutzer und DB-Rollen, systemd-Härtung (ProtectSystem=strict, "
        "leere Capabilities, Syscall-Filter, eingeschränkte Adressfamilien), Audit-Log append-only.",
    ])
    p("Durchgeführte Prüfungen je Version: `docs/sicherheitspruefung-0.2.0.md` bis "
      "`-1.0.0.md` (ASVS-orientiert, mit Schweregrad, Maßnahme und Test). "
      "Abhängigkeiten am 16.12.2026: pip-audit ohne bekannte Schwachstellen, npm audit 0.")
    h2("Restrisiken (akzeptiert bzw. vom Betreiber zu beachten)")
    bullets([
        "SNMP v2c und Home Assistant über HTTP übertragen Zugangsdaten im Klartext – v3 bzw. HTTPS nutzen.",
        "Ein Netzwerkscan kann von IDS/IPS als Angriff gewertet werden.",
        "Freitextfelder können nicht jedes Passwort erkennen.",
        "Berichte und Sicherungen enthalten Aufbau und Adressen des Netzes und sind vertraulich zu behandeln.",
        "Ein externer Penetrationstest wurde nicht durchgeführt.",
    ])

    # 15 --------------------------------------------------------------
    h1("15 Testkonzept und Testergebnisse")
    p("Automatisierte Tests laufen gegen ein echtes PostgreSQL. Externe Systeme werden "
      "nachgebildet: HTTPS-Server mit eigenem Zertifikat für Proxmox, PBS, OPNsense und Home "
      "Assistant, ein SSH-Server (asyncssh), ein echter net-snmp-Agent sowie lokale "
      "TCP-Listener für den Scan.")
    table([
        ["Testart", "Umfang", "Ergebnis"],
        ["Backend (pytest)", "Unit-, Integrations-, API-, Datenbank-, Berechtigungs-, Grenzfall-, "
                             "Last- und Regressionstests", RESULTS["backend"]],
        ["Frontend (Vitest)", "Seiten, Formulare, Rechteanzeige, sichere Darstellung", RESULTS["frontend"]],
        ["Installer (Bash)", "Rückfragen Hostname/IP, Vorschläge, --yes", RESULTS["install"]],
        ["Sicherung/Wiederherstellung", "echtes PostgreSQL: Archiv, Rechte, Schlüssel, Manipulation, Links", RESULTS["backup"]],
        ["Update", "Erfolg, Installationsfehler, API aus, falsche Version (Rollback)", RESULTS["update"]],
        ["Statische Prüfung", "ruff (inkl. Security-Regeln), mypy strict, ESLint, tsc, shellcheck", "ohne Befund"],
        ["Abhängigkeiten", "pip-audit, npm audit", "keine bekannten Schwachstellen"],
    ], [38, 92, 40])
    h2("Last- und Grenzfalltests")
    bullets([
        "300 Gäste mit Adressen und 300 MAC-Tabellen-Verbindungen an einem 48-Port-Switch: "
        "Asset-Liste 0,05 s, Topologie 0,14 s, Hinweise 0,01 s (Testumgebung, 2 vCPU).",
        "50 gleichzeitige Anfragen an die Übersicht: alle erfolgreich.",
        "Gesamtbericht mit 302 Assets: 2,2 s.",
        "Grenzfälle: öffentliche und zu große Netze, 101 Ports, Dokumentation über 200 000 "
        "Zeichen, fehlendes If-Match, ungültige IDs, Sonderzeichen und HTML in Namen.",
    ])
    h2("Nicht automatisiert geprüft")
    bullets([
        "Installation auf einem echten Debian-13-LXC mit systemd und Caddy (Abnahme beim Betreiber).",
        "Anbindung der realen Proxmox-, PBS-, OPNsense-, Home-Assistant- und SNMP-Geräte des Betreibers.",
        "Darstellung der Topologie-Karte im Browser (jsdom hat kein Canvas; getestet ist die Listenansicht).",
    ])

    # 16 --------------------------------------------------------------
    h1("16 Update- und Wartungshinweise")
    table([
        ["Aufgabe", "Vorgehen"],
        ["Aktualisieren", "neues Release entpacken, `sudo ./update.sh` (Sicherung + Rollback)"],
        ["Manuelles Rollback", "`sudo ln -sfn releases/<alt> /opt/nexora/current`, dann "
                               "`sudo nexora-restore /var/backups/nexora/vor-update/<archiv>`"],
        ["Sicherung", "`sudo nexora-backup [--with-reports] [--keep 14]`; Timer `nexora-backup.timer`"],
        ["Wiederherstellen", "`sudo nexora-restore <archiv> [--key <datei>] [--keep-config]`"],
        ["Schlüssel prüfen", "`sudo nexora-manage check-secrets`"],
        ["Status / Logs", "`sudo nexora-manage status`; `journalctl -u nexora-api -u nexora-worker`"],
        ["Debian-Updates", "`apt update && apt full-upgrade`; danach Dienste prüfen"],
        ["Aufräumen", "automatisch: Sitzungen, alte Jobs, Berichte (Aufbewahrung), Clients nach 30 Tagen"],
    ], [38, 132])
    bullets([
        "Den LXC zusätzlich über den PBS sichern; die Nexora-Sicherung ergänzt dies um konsistente "
        "Datenbank-Dumps.",
        "Nach jeder Wiederherstellung `check-secrets` beachten; ohne passenden Schlüssel Tokens und "
        "SSH-Schlüssel neu hinterlegen.",
        "Migrationen laufen bei Installation und Update automatisch; der Worker wird dafür angehalten.",
    ])

    # 17 --------------------------------------------------------------
    h1("17 Bekannte Einschränkungen")
    bullets([
        "Nur Debian 13 amd64 als Zielsystem; nur ein Nexora-Knoten (kein Cluster).",
        "Netzwerkscan nur IPv4, nur private Netze bis /22, ohne ICMP; Geräte, die alle Ports "
        "verwerfen, bleiben unsichtbar.",
        "Home Assistant als ein Asset; einzelne HA-Geräte sind Details, keine eigenen Assets.",
        "SSH-Discovery nur für Debian-basierte Systeme.",
        "PDF-Berichte lokal mit Download; keine Ablage auf SMB/NFS (bewusste Entscheidung für 1.0).",
        "Zugangsreferenzen speichern bewusst keine Passwörter.",
        "Topologie-Karte bei sehr großen Netzen (> 1 000 Knoten) unübersichtlich; Filter nutzen.",
        "Oberflächentexte teils noch in der Sie-Form.",
        "Patch-Management (Updates einspielen, Neustarts) folgt in Version 2.x.",
    ])

    # Changelog ------------------------------------------------------
    h1("Changelog")
    text = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    for line in text.splitlines():
        if line.startswith("Version "):
            h2(line)
        elif line.startswith("- "):
            flow.append(Paragraph(md(line[2:]), S["bullet"], bulletText="•"))


def page(canvas: Any, document: Any) -> None:
    canvas.saveState()
    canvas.setFont(FONT, 7.5)
    canvas.setFillColor(colors.HexColor("#475569"))
    canvas.drawString(document.leftMargin, 10 * mm, f"Nexora {__version__} – Technische Dokumentation")
    canvas.drawRightString(A4[0] - document.rightMargin, 10 * mm, f"Seite {document.page}")
    canvas.restoreState()


def main() -> int:
    build()
    doc = Doc(str(OUT), pagesize=A4, leftMargin=20 * mm, rightMargin=20 * mm, topMargin=18 * mm,
              bottomMargin=18 * mm, title=f"Nexora {__version__} – Dokumentation", author="Nexora")
    doc.multiBuild(flow, onLaterPages=page)
    print(f"{OUT} geschrieben")
    return 0


if __name__ == "__main__":
    sys.exit(main())
