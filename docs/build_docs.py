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
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (
    HRFlowable,
    PageBreak,
    Paragraph,
    Preformatted,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)
from reportlab.platypus.tableofcontents import TableOfContents
from reportlab.graphics.shapes import Drawing, Line, Polygon, Rect, String

from nexora import __version__
from nexora.api.app import create_app
from nexora.core.config import Settings
from nexora.db.base import Base
from nexora.reports.pdf import BOLD, FONT

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "docs" / "Nexora-Dokumentation.pdf"
from nexora.reports.pdf import UNICODE

if UNICODE:
    # <b> im Fließtext auf die fette DejaVu-Schrift abbilden
    pdfmetrics.registerFontFamily(FONT, normal=FONT, bold=BOLD, italic=FONT, boldItalic=BOLD)

MONO = "Courier"
_mono = Path("/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf")
if _mono.is_file():
    pdfmetrics.registerFont(TTFont("NexoraMono", str(_mono)))
    MONO = "NexoraMono"

# Farben (Schiefer und Petrol, gut lesbar auch im Schwarzweißdruck)
INK = colors.HexColor("#0f172a")
MUTED = colors.HexColor("#64748b")
ACCENT = colors.HexColor("#0e7490")
ACCENT_DARK = colors.HexColor("#164e63")
ACCENT_LIGHT = colors.HexColor("#ecfeff")
RULE = colors.HexColor("#cbd5e1")
ZEBRA = colors.HexColor("#f8fafc")
CODE_BG = colors.HexColor("#0f172a")
CODE_FG = colors.HexColor("#e2e8f0")

base = ParagraphStyle("b", fontName=FONT, fontSize=9.5, leading=14, spaceAfter=5, textColor=INK)
S = {
    "body": base,
    "small": ParagraphStyle("s", parent=base, fontSize=8, leading=10.5, textColor=MUTED),
    "cell": ParagraphStyle("c", parent=base, fontSize=8.2, leading=10.6, spaceAfter=0),
    "cellh": ParagraphStyle("ch", parent=base, fontName=BOLD, fontSize=8.2, leading=10.6,
                            spaceAfter=0, textColor=colors.white),
    "kicker": ParagraphStyle("k", parent=base, fontName=BOLD, fontSize=9, leading=11,
                             textColor=ACCENT, spaceAfter=2),
    "h1": ParagraphStyle("h1", parent=base, fontName=BOLD, fontSize=20, leading=24,
                         spaceAfter=4, textColor=INK),
    "h2": ParagraphStyle("h2", parent=base, fontName=BOLD, fontSize=11.5, leading=15,
                         spaceBefore=10, spaceAfter=5, textColor=ACCENT_DARK),
    "bullet": ParagraphStyle("bl", parent=base, leftIndent=13, bulletIndent=2, spaceAfter=3,
                             bulletColor=ACCENT, bulletFontName=BOLD, bulletFontSize=11),
    "code": ParagraphStyle("code", fontName=MONO, fontSize=7.8, leading=10,
                           textColor=CODE_FG),
    "note": ParagraphStyle("n", parent=base, fontSize=9, leading=13, spaceAfter=0),
    "noteh": ParagraphStyle("nh", parent=base, fontName=BOLD, fontSize=9, leading=12,
                            spaceAfter=2, textColor=ACCENT_DARK),
    "toc1": ParagraphStyle("toc1", parent=base, fontSize=10.5, leading=19, spaceAfter=0),
    "toch": ParagraphStyle("toch", parent=base, fontName=BOLD, fontSize=20, leading=24,
                           spaceAfter=14),
    "fact": ParagraphStyle("f", parent=base, fontName=BOLD, fontSize=18, leading=20,
                           textColor=ACCENT, spaceAfter=0),
    "factl": ParagraphStyle("fl", parent=base, fontSize=8, leading=10, textColor=MUTED,
                            spaceAfter=0),
}


class Doc(SimpleDocTemplate):
    """Merkt sich den aktuellen Kapiteltitel für die Kopfzeile und füllt das Inhaltsverzeichnis."""

    # Seite → Kapitel; bleibt über die Durchläufe von multiBuild erhalten
    chapters: dict[int, str] = {}

    def afterFlowable(self, flowable: Any) -> None:  # noqa: N802 - ReportLab-API
        if isinstance(flowable, Paragraph) and flowable.style.name == "h1":
            self.chapters[self.page] = flowable.getPlainText()
            self.notify("TOCEntry", (0, getattr(flowable, "toc_text", flowable.getPlainText()),
                                     self.page))

    def chapter_for(self, page: int) -> str:
        starts = [p for p in self.chapters if p <= page]
        return self.chapters[max(starts)] if starts else ""


def md(text: str) -> str:
    """Kleine Auszeichnung für Fließtext: **fett**, `code`."""
    out = escape(text)
    out = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", out)
    return re.sub(r"`([^`]+)`", rf'<font face="{MONO}" color="#155e75">\1</font>', out)


flow: list[Any] = []


def h1(text: str) -> None:
    """Kapitelanfang: neue Seite, Kapitelnummer als Kicker, Titel, Akzentlinie."""
    flow.append(PageBreak())
    number, _, title = text.partition(" ")
    if number.isdigit():
        flow.append(Paragraph(f"KAPITEL {number}", S["kicker"]))
    else:
        title = text
    heading = Paragraph(escape(title if number.isdigit() else text), S["h1"])
    heading.toc_text = f"{number}   {title}" if number.isdigit() else text
    flow.append(heading)
    flow.append(HRFlowable(width=28 * mm, thickness=2.5, color=ACCENT, hAlign="LEFT",
                           spaceBefore=2, spaceAfter=12))


def h2(text: str) -> None:
    flow.append(Paragraph(escape(text), S["h2"]))


def p(text: str) -> None:
    flow.append(Paragraph(md(text), S["body"]))


def bullets(items: list[str]) -> None:
    for item in items:
        flow.append(Paragraph(md(item), S["bullet"], bulletText="•"))


def code(text: str) -> None:
    block = Table([[Preformatted(text.strip("\n"), S["code"])]], colWidths=[170 * mm])
    block.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), CODE_BG),
        ("LEFTPADDING", (0, 0), (-1, -1), 9),
        ("RIGHTPADDING", (0, 0), (-1, -1), 9),
        ("TOPPADDING", (0, 0), (-1, -1), 7),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 7),
        ("ROUNDEDCORNERS", [3, 3, 3, 3]),
    ]))
    flow.append(block)
    flow.append(Spacer(1, 3 * mm))


def note(title: str, text: str) -> None:
    """Hervorgehobener Hinweis mit Akzentbalken links."""
    box = Table([[[Paragraph(escape(title), S["noteh"]), Paragraph(md(text), S["note"])]]],
                colWidths=[170 * mm])
    box.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), ACCENT_LIGHT),
        ("LINEBEFORE", (0, 0), (0, -1), 3, ACCENT),
        ("LEFTPADDING", (0, 0), (-1, -1), 10),
        ("RIGHTPADDING", (0, 0), (-1, -1), 10),
        ("TOPPADDING", (0, 0), (-1, -1), 7),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 8),
    ]))
    flow.append(Spacer(1, 1 * mm))
    flow.append(box)
    flow.append(Spacer(1, 4 * mm))


def architecture() -> Drawing:
    """Architekturbild: Browser → Caddy → API/Worker → PostgreSQL, Worker → Quellen."""
    d = Drawing(170 * mm, 96 * mm)
    W = 170 * mm

    def box(x: float, y: float, w: float, h: float, title: str, sub: str, fill: Any,
            fg: Any = INK) -> None:
        d.add(Rect(x, y, w, h, rx=5, ry=5, fillColor=fill, strokeColor=None))
        d.add(String(x + w / 2, y + h / 2 + 2, title, fontName=BOLD, fontSize=9.5,
                     fillColor=fg, textAnchor="middle"))
        d.add(String(x + w / 2, y + h / 2 - 9, sub, fontName=FONT, fontSize=7,
                     fillColor=fg if fg != INK else MUTED, textAnchor="middle"))

    def arrow(x1: float, y1: float, x2: float, y2: float, label: str = "") -> None:
        d.add(Line(x1, y1, x2, y2, strokeColor=ACCENT, strokeWidth=1.3))
        # Pfeilspitze (senkrecht nach unten oder waagerecht)
        if x1 == x2:
            sign = -1 if y2 < y1 else 1
            d.add(Polygon([x2, y2, x2 - 3, y2 - sign * 5, x2 + 3, y2 - sign * 5],
                          fillColor=ACCENT, strokeColor=None))
        if label:
            d.add(String(x1 + 4, (y1 + y2) / 2 - 3, label, fontName=FONT, fontSize=7,
                         fillColor=MUTED))

    light = colors.HexColor("#e0f2fe")
    cx = 62 * mm  # Mitte des Hauptstrangs
    box(cx - 40 * mm, 82 * mm, 80 * mm, 13 * mm, "Browser", "React-SPA, HTTPS", ZEBRA)
    arrow(cx, 82 * mm, cx, 73 * mm, "HTTPS")
    box(cx - 40 * mm, 59 * mm, 80 * mm, 14 * mm, "Caddy", "TLS (interne CA), CSP, statische Dateien",
        light)
    arrow(cx - 33 * mm, 59 * mm, cx - 33 * mm, 50 * mm, "/api/*")
    box(cx - 62 * mm, 35 * mm, 58 * mm, 15 * mm, "nexora-api", "FastAPI · 127.0.0.1:8100",
        ACCENT_DARK, colors.white)
    box(cx + 4 * mm, 35 * mm, 58 * mm, 15 * mm, "nexora-worker", "Jobs · Zeitpläne · Discovery",
        ACCENT_DARK, colors.white)
    arrow(cx - 33 * mm, 35 * mm, cx - 33 * mm, 26 * mm)
    arrow(cx + 33 * mm, 35 * mm, cx + 33 * mm, 26 * mm)
    box(cx - 62 * mm, 12 * mm, 124 * mm, 14 * mm, "PostgreSQL",
        "Unix-Socket · Peer-Authentifizierung · getrennte Rollen", light)
    # Quellen rechts, per Klammer mit dem Worker verbunden
    sources = ["Proxmox VE / PBS", "OPNsense", "Home Assistant", "SSH (Debian)", "SNMP / LLDP",
               "Netzwerkscan"]
    sx = W - 33 * mm
    d.add(String(W - 17 * mm, 92 * mm, "Quellen (nur lesend)", fontName=BOLD, fontSize=8,
                 fillColor=ACCENT_DARK, textAnchor="middle"))
    ys = []
    for i, name in enumerate(sources):
        y = 80 * mm - i * 11 * mm
        ys.append(y + 3.25 * mm)
        d.add(Rect(sx, y, 32 * mm, 6.5 * mm, rx=3, ry=3, fillColor=ZEBRA,
                   strokeColor=RULE, strokeWidth=0.5))
        d.add(String(sx + 16 * mm, y + 2.1 * mm, name, fontName=FONT, fontSize=7, fillColor=INK,
                     textAnchor="middle"))
        d.add(Line(sx - 5 * mm, y + 3.25 * mm, sx, y + 3.25 * mm, strokeColor=ACCENT,
                   strokeWidth=1))
    dash = {"strokeColor": ACCENT, "strokeWidth": 1.2, "strokeDashArray": [3, 2]}
    d.add(Line(sx - 5 * mm, min(ys), sx - 5 * mm, max(ys), **dash))
    d.add(Line(cx + 62 * mm, 42.5 * mm, sx - 5 * mm, 42.5 * mm, **dash))
    return d


def table(rows: list[list[str]], widths: list[float]) -> None:
    data = [[Paragraph(md(c), S["cellh" if i == 0 else "cell"]) for c in row]
            for i, row in enumerate(rows)]
    t = Table(data, colWidths=[w * mm for w in widths], repeatRows=1)
    style: list[Any] = [
        ("BACKGROUND", (0, 0), (-1, 0), ACCENT_DARK),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LINEBELOW", (0, 1), (-1, -1), 0.4, RULE),
        ("TOPPADDING", (0, 0), (-1, -1), 4),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
        ("LEFTPADDING", (0, 0), (-1, -1), 5),
    ]
    style += [("BACKGROUND", (0, r), (-1, r), ZEBRA) for r in range(2, len(rows), 2)]
    t.setStyle(TableStyle(style))
    flow.append(t)
    flow.append(Spacer(1, 4 * mm))


def facts(items: list[tuple[str, str]]) -> None:
    """Kennzahlen-Leiste (große Zahl, kleine Beschriftung)."""
    cells = [[Paragraph(escape(v), S["fact"]), Paragraph(escape(k), S["factl"])] for k, v in items]
    t = Table([cells], colWidths=[170 * mm / len(items)] * len(items))
    t.setStyle(TableStyle([
        ("BOX", (0, 0), (-1, -1), 0.5, RULE),
        ("LINEAFTER", (0, 0), (-2, -1), 0.5, RULE),
        ("TOPPADDING", (0, 0), (-1, -1), 8),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 8),
        ("LEFTPADDING", (0, 0), (-1, -1), 9),
    ]))
    flow.append(t)
    flow.append(Spacer(1, 5 * mm))


# ====================================================================== Inhalt
# Testergebnisse dieses Standes (Läufe vom Erstellungstag, siehe Abschnitt 15)
RESULTS = {
    "backend": "500 Tests bestanden, Abdeckung 92 %",
    "frontend": "115 Tests bestanden",
    "install": "18 Tests bestanden",
    "backup": "24 Tests bestanden",
    "update": "13 Tests bestanden",
}


def build() -> None:
    # Titelseite: wird vollständig in title_page() gezeichnet
    flow.append(Spacer(1, 1))
    flow.append(PageBreak())
    flow.append(Paragraph("Inhalt", S["toch"]))
    toc = TableOfContents()
    toc.levelStyles = [S["toc1"]]
    toc.dotsMinLevel = 0
    flow.append(toc)

    # 2 ---------------------------------------------------------------
    h1("2 Projektbeschreibung und Zielsetzung")
    p("Nexora dokumentiert ein Homelab weitgehend automatisch. Vorbild für den Funktionsumfang "
      "ist IT Glue; Nexora ist jedoch eine eigenständige, selbst gehostete Software ohne "
      "Verbindung zu IT Glue. Ziel der Version 1.0 ist eine vollständige, aktuelle und "
      "nachvollziehbare Dokumentation: Was läuft wo, wie hängt es zusammen, wie ist es "
      "gesichert und wo finden sich die Zugänge. Version 1.1 ergänzt Updates per Klick aus "
      "GitHub-Releases und trennt „Läuft auf“ von „Verbunden mit“. Version 1.2 macht eine "
      "zusätzliche Word-Dokumentation überflüssig: Standorte, frei definierbare Vorlagen für "
      "Internetzugang, WLAN, Lizenzen, USV, Sicherungskonzept, Software-Anleitungen und Konten, "
      "wichtige Hinweise, Ablaufwarnungen und ein verschlüsselter Notfallexport mit allen "
      "Zugangsdaten.")
    p("In einer späteren Ausbaustufe (2.x) soll Nexora auch Wartung und Updates steuern "
      "(Patch-Management mit Freigabe, Backup-Gate und Neustart-Steuerung). Die Architektur "
      "ist darauf vorbereitet (Job-Engine, Paketbestand je Asset, SSH-Zugang), die Funktionen "
      "selbst sind nicht Bestandteil von 1.0.")
    facts([
        ("Quellen", "6"),
        ("Asset-Typen", "16"),
        ("mitgelieferte Vorlagen", "9"),
        ("automatisierte Tests", "640"),
        ("Testabdeckung Backend", "92 %"),
    ])
    h2("Leitlinien")
    bullets([
        "Nur lesender Zugriff auf alle Quellen; Nexora ändert an den Zielsystemen nichts.",
        "Neue Funde werden erst nach Freigabe übernommen (optional automatisch je Quelle).",
        "Von Hand gepflegte Werte haben Vorrang und werden von der Discovery nicht überschrieben.",
        "Discovery arbeitet ohne Passwörter der Zielsysteme; Nexora speichert nur verschlüsselte "
        "API-Tokens, Schlüssel und – auf Wunsch – verschlüsselte Passwörter in den Zugängen.",
        "Einfacher Betrieb: ein Debian-13-LXC, systemd, PostgreSQL, Caddy.",
    ])

    # 3 ---------------------------------------------------------------
    h1("3 Funktionsübersicht")
    table([
        ["Bereich", "Funktionen"],
        ["Inventar", "Assets (16 Typen, u. a. USV) mit Funktion, Standort, „Läuft auf“ (Host) und „Verbunden mit“ (Netzanbindung), "
                     "Schnittstellen, IP-Adressen, Netze/VLANs mit DNS-Suffix, DHCP-Bereich, "
                     "IPv6-Präfix und Netzart, Eigenschaften, Änderungshistorie, gesperrte Felder"],
        ["Standorte", "z. B. Wohnhaus und Ferienhaus; Zuordnung von Assets, Netzen und Einträgen, "
                      "Filter in Listen, Kapitel im Bericht"],
        ["Discovery Proxmox VE", "Knoten, VMs, LXC, Ressourcen, Netzwerk, Gateway/DNS, Zuordnung der Gäste"],
        ["Discovery PBS", "Datastores, Sicherungsstand je Gast (Anzahl, letzte Sicherung, Verify)"],
        ["Discovery OPNsense", "Schnittstellen, VLANs, Netze (automatisch), DHCP-Leases, ARP"],
        ["Discovery Home Assistant", "Version, Integrationen, Bereiche, Geräte, Entitäten (ein Asset)"],
        ["SSH (Debian)", "Betriebssystem, Pakete und Updates, Dienste, Ports, Docker, Netzwerk"],
        ["SNMP v1/v2c/v3", "Systemdaten, Ports, VLANs, MAC-Tabellen, LLDP-Nachbarn"],
        ["Netzwerkscan", "TCP-Scan privater Netze bis /22, Treffer als Netzwerk-Clients"],
        ["Netzwerk-Clients", "Unbekannte Geräte aus DHCP, ARP und Scan; Übernahme als Asset"],
        ["Topologie", "Interaktive Karte aus Host/Gast, „Verbunden mit“, LLDP, MAC-Tabelle, Netzen, "
                      "manuellen Kanten; verschachtelte Gäste als Baum; Filter nach Typ und VLAN, "
                      "Seitenleiste mit Kurzinfo, Export als PNG"],
        ["Dokumentation", "Markdown je Asset, Dienstverzeichnis, Zugänge mit Kategorie, "
                          "verschlüsseltem Passwort und weiteren Geheimnissen (Kopieren in die "
                          "Zwischenablage nur mit Recht je Benutzer), Zugang auf weitere Assets kopieren"],
        ["Vorlagen und Einträge", "Frei definierbare Dokumentationsarten (wie Flexible Assets): "
                                  "Text, Markdown, Zahl, Datum, Auswahl, URL, Ja/Nein, Verweise und "
                                  "verschlüsselte Geheimnisfelder; mitgeliefert: Wichtige Hinweise, "
                                  "Internetzugang, WLAN (mit QR-Code), E-Mail und Provider, Lizenz, "
                                  "USV, Sicherungskonzept, Software-Anleitung, Konto"],
        ["Wichtig und Ablaufdaten", "Angeheftete Einträge oben in der Übersicht; Warnung 30 Tage "
                                    "vor Ablauf (Vertrag, Lizenz, Batterie, Restore-Test)"],
        ["Notfallexport", "Gesamtdokumentation mit allen Geheimnissen als PDF und JSON in einem "
                          "AES-256-verschlüsselten 7z-Archiv"],
        ["Übersicht", "Kennzahlen, Hinweise, Kreisdiagramme „Assets nach Typ“, „Betriebssysteme“ "
                      "und „Erreichbarkeit“, erste Schritte nach der Installation"],
        ["Suche", "Globale Suche im Kopf (Taste /) über Assets, Netze, Dienste, Zugänge, "
                  "Einträge und Standorte (ohne Geheimnisse)"],
        ["Statusampel", "erreichbar, länger nicht gesehen (> 24 h), fehlt, unbekannt – in Liste, "
                        "Asset und Topologie"],
        ["Hinweise", "PBS auf dem gesicherten Host, Sicherungen, Dienste, Sicherheitsupdates, "
                     "fällige Ablaufdaten"],
        ["Berichte", "PDF-Gesamtbericht als Kurzfassung oder vollständig (auch wöchentlich), "
                     "Bericht je Asset, Vorschau im Browser, Mehrfachlöschen, Aufbewahrung"],
        ["Verwaltung", "Benutzer (Admin, Read-only), TOTP, Sitzungen, Audit-Log, Jobs"],
        ["Betrieb", "Installer, Update mit Rollback – auch per Klick aus GitHub-Releases mit "
                    "täglicher Prüfung –, Sicherung und Wiederherstellung"],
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
    flow.append(architecture())
    flow.append(Spacer(1, 4 * mm))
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
  migrations/   Alembic-Revisionen 0001 … 0014
  discovery/    HTTPS-Client, Proxmox VE, PBS, OPNsense, Home Assistant, Abgleich
  ssh/ snmp/    Collector für SSH und SNMP (inkl. nexora-helper, Setup-Skript)
  scan/         Netzwerkscan
  reports/      Datensammlung und PDF-Erzeugung
  knowledge/    Felddefinitionen und mitgelieferte Vorlagen
  emergency/    Notfallexport und 7z-Schreiber (AES-256)
  jobs/         Job-Engine, Worker, Zeitpläne, Job-Handler
  services/     Fachlogik (Assets, Netze, Discovery, Doku, Topologie, Berichte …)
  security/     Passwörter (Argon2id), TOTP, SecretBox
  update/       GitHub-Client, Zustand und Root-Updater für Updates
  cli.py        nexora-manage
backend/tests/  pytest (Unit, Integration gegen PostgreSQL, Nachbildungen der Quellen)
frontend/src/   api/, auth/, components/, pages/ (+ *.test.tsx)
deploy/         install.sh, update.sh, backup.sh, restore.sh, build-release.sh,
                systemd/, caddy/, config/, tests/
.github/        CI (Tests) und Release (Paket an GitHub-Releases hängen)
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
        ["/var/lib/nexora/update-request", "Update-Auftrag der API (0700 nexora-api)"],
        ["/var/lib/nexora-update", "Status und Protokoll des Updaters (0755 root)"],
        ["/var/backups/nexora", "Sicherungen (0700 root)"],
        ["/usr/local/sbin/nexora-manage, nexora-backup, nexora-restore", "Verwaltungsbefehle"],
    ], [75, 95])

    # 8 ---------------------------------------------------------------
    h1("8 Datenbankmodell und Datenstrukturen")
    p("PostgreSQL-Schema in `public`, verwaltet durch Alembic (aktuelle Revision "
      "`0014_knowledge`). Die folgende Übersicht ist aus den SQLAlchemy-Modellen erzeugt.")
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
        "asset.parent_id = „Läuft auf“ (Host, z. B. Proxmox-Knoten → Gäste); "
        "asset.connected_to_id = „Verbunden mit“ (Netzanbindung, z. B. Firewall → LXC, Switch → Gerät). "
        "Die Topologie nutzt „Verbunden mit“, sonst „Läuft auf“; Kreise werden abgewiesen.",
        "interface → asset, ip_address → interface und optional network.",
        "asset_identity ordnet externe Schlüssel und MACs einem Asset zu (Grundlage des Abgleichs).",
        "asset_fact speichert Eigenschaften als JSONB mit Herkunft; change_event die Historie.",
        "interface_link: LLDP-Nachbarn und MAC-Tabellen-Einträge je Port; topology_edge: manuelle Kanten.",
        "secret: verschlüsselte Geheimnisse; Quellen, SSH-Identität, SNMP-Profile und der "
        "GitHub-Token für Updates verweisen darauf.",
        "app_setting: u. a. Ergebnis der letzten Update-Prüfung (update.latest).",
        "site: Standorte; asset.site_id, network.site_id und doc_record.site_id verweisen darauf.",
        "doc_template: Vorlagen mit Felddefinitionen (JSONB); doc_record: Einträge mit Feldwerten "
        "ohne Geheimnisse (JSONB, Verweise als IDs) und „Wichtig“-Kennzeichen; "
        "doc_record_secret: je Geheimnisfeld ein Verweis auf secret.",
        "access_secret: weitere Geheimnisse eines Zugangs (Bezeichnung + Verweis auf secret).",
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
        ["GitHub (Updates)", "REST-API api.github.com (Releases), optional Fine-grained Token mit "
                             "„Contents: Read-only“; Downloads nur von GitHub-Hosts"],
    ], [38, 132])

    # 10 --------------------------------------------------------------
    h1("10 Installationsanleitung")
    p("Blanko-Installation in einem frischen Debian-13-LXC mit einem Befehl (als root). "
      "`get-nexora.sh` lädt das neueste Release, prüft die SHA-256-Prüfsumme, schlägt Hostname "
      "mit DNS-Suffix und IP-Adresse vor und startet `install.sh`:")
    code("""
curl -fsSL https://raw.githubusercontent.com/valoryn93/nexora/main/deploy/get-nexora.sh | bash
""")
    p("Bei einem privaten Repository gibt man vorher einen Fine-grained Token (nur dieses "
      "Repository, Contents: Read-only) als `NEXORA_GITHUB_TOKEN` an. Alternativ das Archiv "
      "`nexora-1.2.4.tar.gz` von Hand kopieren und installieren:")
    code("""
tar -xzf nexora-1.2.4.tar.gz && cd nexora-1.2.3
sha256sum -c SHA256SUMS
sudo ./install.sh
""")
    p("Das Skript fragt Hostname und IP-Adresse ab (Enter übernimmt den Vorschlag). Es "
      "installiert die Pakete, legt Benutzer, Datenbank, Master-Schlüssel und Konfiguration an, "
      "führt die Migrationen aus, richtet systemd-Dienste und Caddy ein und gibt am Ende die "
      "Adresse, das Root-Zertifikat und das Startpasswort des Benutzers `admin` aus.")
    note("Wichtig: Master-Schlüssel sichern",
         "Der Schlüssel ist nie Teil einer Sicherung. Einmalig exportieren mit "
         "`sudo nexora-backup --export-key /root/nexora-master.key`, im Passwortmanager ablegen "
         "und die Datei danach löschen. Ohne ihn sind Tokens, SSH-Schlüssel und Zwei-Faktor-"
         "Geheimnisse nach einer Wiederherstellung unlesbar.")
    bullets([
        "Root-Zertifikat `/etc/nexora/ca-root.crt` auf den Clients als vertrauenswürdige CA importieren.",
        "Optional tägliche Sicherung: `sudo systemctl enable --now nexora-backup.timer`.",
        "Für automatisierte Läufe: `--yes`, `--hostname`, `--address`, `--no-address`.",
    ])
    h2("Aktualisierung")
    p("Ab Version 1.1 per Klick unter Verwaltung › System › Updates (siehe Kapitel 16). "
      "Von 1.0.0 auf 1.1.0 einmalig von Hand, weil 1.0.0 die Update-Funktion noch nicht hat:")
    code("""
unzip nexora-<neu>.zip && cd nexora-<neu>
sudo ./update.sh
""")
    note("Rollback inklusive",
         "update.sh sichert vorher, installiert, prüft API, Version und Worker und setzt bei einem "
         "Fehler automatisch auf die vorherige Version samt Datenbankstand zurück. Die Update-"
         "Funktion der Oberfläche nutzt genau dieses Skript.")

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
        ["update", "repository (valoryn93/nexora), timeout_seconds (20), max_download_bytes "
                   "(512 MiB), install_timeout_seconds (3600)", "Updates aus GitHub-Releases"],
        ["logging", "level (INFO), format (json)", "Ausgabe ins Journal"],
    ], [24, 88, 58])
    h2("Quellen einrichten")
    bullets([
        "**Proxmox VE/PBS**: Discovery › Quellen › Neu; Token-Befehle stehen im Formular; "
        "Zertifikat prüfen und Fingerabdruck bestätigen.",
        "**OPNsense**: Benutzer mit lesenden Rechten und API-Schlüssel anlegen.",
        "**Home Assistant**: Langlebiges Zugangstoken (Admin für Bereiche/Geräte); HTTP nur mit Warnung.",
        "**SSH**: Discovery › SSH; den Befehl für das Zielsystem als root ausführen (fragt nach, "
        "installiert sudo bei Bedarf), Hostkey bestätigen.",
        "**SNMP**: Profil (v3 empfohlen) anlegen, Geräte per IP hinzufügen; Diagnose mit "
        "`sudo nexora-manage snmp-test <IP> --community <Wert>`.",
    ])

    # 12 --------------------------------------------------------------
    h1("12 Bedienungsanleitung")
    table([
        ["Menü", "Inhalt"],
        ["Kopfzeile", "Globale Suche (Taste /, Pfeiltasten, Eingabe öffnet den Treffer)"],
        ["Übersicht", "Kennzahlen (Assets, Netze, Quellen, Berichte), Hinweise, offene Freigaben, "
                      "unbekannte Geräte, Warnung bei ausgefallenem Worker, Kreisdiagramme; für "
                      "Admins „Erste Schritte“ bis zum ersten Bericht"],
        ["Inventar › Assets", "Tabelle mit Statusampel, IP-Adresse, Betriebssystem, Host und „zuletzt "
                              "gesehen“; Suche und Filter wirken sofort und stehen in der Adresse. "
                              "Beim Bearbeiten „Läuft auf“ (Host) und „Verbunden mit“ (Gerät, "
                              "hinter dem es im Netz hängt). Admins können mehrere Assets in der Liste "
                              "markieren und „Verbunden mit“, „Läuft auf“, Standort oder Funktion "
                              "gemeinsam setzen (ganz oder gar nicht). "
                              "Detail mit Reitern Übersicht (inkl. Netzwerk, Schnittstellen, „Läuft "
                              "hier“, „Hier angebunden“), "
                              "Dokumentation, Dienste & Zugänge, Systemdaten (System, Links, SNMP, SSH, "
                              "alle Eigenschaften auf Wunsch), Historie; Knopf „PDF-Bericht“"],
        ["Inventar › Netze", "Netze/VLANs mit Adressbelegung, Standort, Netzart, DNS-Server 1 und 2, "
                             "DNS-Suffix, DHCP-Bereich (Kurzform 192.168.20.10-199) und IPv6-Präfix; "
                             "Filter nach Standort; Admins markieren mehrere Netze und setzen "
                             "Standort, Netzart oder DNS-Suffix gemeinsam"],
        ["Inventar › Standorte", "Standorte anlegen; Links zu den Assets, Netzen und Einträgen des "
                                 "Standorts"],
        ["Inventar › Topologie", "Karte im Stil eines Netzwerk-Controllers: Firewall/Router oben, "
                                 "Switches darunter, Geräte unter ihrem Switch, Gäste untereinander "
                                 "unter Host bzw. Anbindung (verschachtelt als Baum, Gäste mit eigenen "
                                 "Gästen zuletzt); Ports und Bridge/VLAN unter dem Gerätenamen; Rahmen "
                                 "gelb/rot für länger nicht gesehen/fehlt; Klick zeigt eine Seitenleiste; "
                                 "Filter; PNG-Export; Listenansicht; manuelle Verbindungen"],
        ["Inventar › Dienste / Zugänge", "Gesamtlisten über alle Assets; Zugänge mit Kategorie "
                                         "(Filter), Passwort und weitere Geheimnisse („Geheimnis +“) "
                                         "kopieren; Zugang auf weitere Assets kopieren"],
        ["Dokumentation › Einträge", "Alle Einträge nach Vorlage (Leiste oben), Suche in Titel und "
                                     "Feldern, Filter nach Standort; „Neuer Eintrag“ wählt die Art "
                                     "und zeigt deren Felder. Im Eintrag: Geheimnisse kopieren, als "
                                     "wichtig anheften, bei WLAN QR-Code zum Verbinden"],
        ["Dokumentation › Vorlagen", "nur Admins: Felder der Vorlagen anpassen (Reihenfolge, "
                                     "Pflichtfeld, Auswahlwerte, Ablaufwarnung, Hilfetext) und eigene "
                                     "Vorlagen anlegen"],
        ["Discovery › Quellen", "Reiter API-Quellen (Proxmox, PBS, OPNsense, Home Assistant), SNMP "
                                "und Netzwerkscan; „Alle Quellen jetzt abfragen“; neue Quelle per "
                                "Assistent in vier Schritten (Adresse, Zertifikat, Token, Prüfen)"],
        ["Discovery › Freigabe", "Eindeutige Funde vorausgewählt, mit einem Klick übernehmbar; Funde, "
                                 "die einem Asset ähneln, gesondert mit „zuordnen“ als Vorschlag"],
        ["Discovery › Clients", "Geräte aus DHCP, ARP und Scan; Sofortsuche; nach einem Scan nur die "
                                "gefundenen Geräte, neue hervorgehoben; als Asset übernehmen"],
        ["Discovery › SSH", "SSH-Zugang je Asset, Hostkeys, Zeitplan"],
        ["Verwaltung › System", "Systemstatus (API, Datenbank, Worker), Programmversion, Updates "
                                "(prüfen, Versionshinweise, installieren, Fortschritt und Protokoll, "
                                "GitHub-Token), Job-Engine mit Zeitplänen, Wartung"],
        ["Verwaltung › Berichte", "Kurzfassung oder vollständig erstellen (die Seite zeigt den "
                                  "Fortschritt), ansehen, herunterladen, einzeln oder mehrere löschen; "
                                  "Notfallexport (verschlüsseltes Archiv mit allen Geheimnissen)"],
        ["Übersicht › Fehlgeschlagene Jobs", "Fehlgeschlagene und unterbrochene Jobs der letzten 24 "
                                             "Stunden; Admins löschen Meldungen einzeln oder alle"],
        ["Verwaltung › Jobs", "Protokoll laufender und abgeschlossener Jobs; gestartet werden sie "
                              "dort, wo sie gebraucht werden"],
        ["Verwaltung › Benutzer / Audit-Log", "nur Admins; Recht „Passwörter abrufen“ je Benutzer"],
        ["Mein Konto (Kopfzeile)", "Passwort, Zwei-Faktor (QR-Code), Sitzungen"],
    ], [45, 125])
    h2("Typische Abläufe")
    bullets([
        "**Erstinventur**: der Karte „Erste Schritte“ auf der Übersicht folgen: Proxmox-Quelle per "
        "Assistent anlegen (fragt gleich ab) → Freigabe › „Alle eindeutigen übernehmen“ → "
        "PBS und OPNsense ergänzen → SSH für Hosts → SNMP für Switches → Scan für den Rest.",
        "**Gerät dokumentieren**: Asset öffnen → Dokumentation bearbeiten (Markdown) → Dienste "
        "und Zugänge (optional mit verschlüsseltem Passwort) eintragen; gleiche Zugänge über "
        "„Kopieren …“ auf weitere Assets übertragen.",
        "**Gerät finden**: `/` drücken, Name, IP oder Dienst tippen, Eingabe.",
        "**Word-Dokumentation ablösen**: Standorte anlegen → Netze um DNS-Suffix und DHCP-Bereich "
        "ergänzen → Funktion je Asset eintragen → unter Dokumentation Internetzugang, WLAN, "
        "E-Mail/Provider, Lizenzen, USV, Sicherungskonzept, Software-Anleitungen und Konten "
        "erfassen → Hinweise für den Ernstfall als „Wichtig“ anheften → Notfallexport erstellen "
        "und offline aufbewahren.",
        "**Notfallexport**: Verwaltung › Berichte › „Notfallexport erstellen …“, Anmeldepasswort "
        "und eine eigene Passphrase eingeben, Archiv speichern (USB-Stick, Safe). Öffnen mit "
        "7-Zip (Windows), Keka (macOS) oder `7z x` (Linux). Nach Änderungen an Zugangsdaten neu "
        "erzeugen.",
        "**Abnahme/Übergabe**: Verwaltung › Berichte › Kurzfassung oder vollständig erstellen, "
        "ansehen und herunterladen.",
    ])

    # 13 --------------------------------------------------------------
    h1("13 Benutzer- und Rechteverwaltung")
    table([
        ["Rolle", "Rechte"],
        ["Admin", "alles: Assets, Netze und Standorte ändern, Quellen, SSH, SNMP, Scans, Berichte "
                  "erstellen/löschen, Dokumentation, Vorlagen, Benutzer, Audit-Log"],
        ["Read-only", "alles lesen inkl. Dokumentation, Zugänge (ohne Passwort) und Berichte "
                      "(Download); keine Änderungen, keine Scans, kein Audit-Log, keine Benutzerverwaltung"],
        ["Recht „Passwörter abrufen“", "je Benutzer zuschaltbar (unabhängig von der Rolle): Passwörter "
                                       "und weitere Geheimnisse der Zugänge sowie Geheimnisfelder der "
                                       "Einträge kopieren oder 30 Sekunden im Klartext anzeigen, WLAN-QR-Code anzeigen "
                                       "und herunterladen; "
                                       "zusammen mit der Rolle Admin auch den Notfallexport erstellen. "
                                       "Jeder Abruf steht im Audit-Log. Standard: aus"],
    ], [42, 128])
    bullets([
        "Lokale Benutzer mit Argon2id-Passwörtern; Startpasswort muss bei der ersten Anmeldung "
        "geändert werden.",
        "Zwei-Faktor-Anmeldung (TOTP) optional je Benutzer, mit Wiederherstellungscodes.",
        "Sperre nach 10 Fehlversuchen für 15 Minuten; Sitzungen laufen nach 30 Minuten "
        "Inaktivität bzw. 12 Stunden ab und lassen sich einzeln beenden.",
        "Admins ändern Anmeldename und Anzeigename eines Benutzers unter Verwaltung › Benutzer "
        "(„Namen ändern“, auch beim eigenen Konto); bestehende Sitzungen bleiben gültig, die "
        "Anmeldung gilt danach nur mit dem neuen Namen, das Audit-Log hält alt und neu fest.",
        "Notfallzugang: `sudo nexora-manage reset-password <Benutzername> --disable-totp` "
        "(Standard `admin`, nach einer Umbenennung der neue Name).",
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
        "Geheimnisse: AES-256-GCM mit AAD, Master-Schlüssel getrennt, nie in Listen, Logs, "
        "Audit-Log oder Berichten; Sicherungen enthalten sie nur verschlüsselt (ohne Schlüssel).",
        "Passwörter der Zugänge: Abruf nur per POST mit CSRF-Token, nur mit dem Recht des "
        "Benutzers, Antwort mit `Cache-Control: no-store`, jeder Abruf im Audit-Log. Beim "
        "Kopieren eines Zugangs auf weitere Assets (nur Admin) wird das Passwort serverseitig je "
        "Kopie neu verschlüsselt; der Wert verlässt den Server nicht.",
        "Globale Suche nur angemeldet, Muster werden maskiert, je Gruppe höchstens acht Treffer, "
        "nie Passwörter oder Geheimnisfelder.",
        "Vorlagen und Einträge: Geheimnisfelder liegen nie in den Feldwerten, sondern einzeln "
        "verschlüsselt im Secret-Speicher; Felddefinitionen und Werte werden je Typ streng geprüft "
        "(Länge, Format, Auswahl, URL-Schema, Verweise müssen existieren); Text- und Markdown-"
        "Felder lehnen offensichtliche Klartextpasswörter ab.",
        "Notfallexport: nur Admins mit dem Recht „Passwörter abrufen“ und erneuter Eingabe des "
        "Anmeldepassworts; Passphrase nach Passwortrichtlinie und ungleich dem Anmeldepasswort; "
        "7z mit AES-256 (Schlüssel per SHA-256 über 2^19 Runden, auch Dateinamen verschlüsselt); "
        "der Klartext entsteht nur im Arbeitsspeicher; Erfolg und Ablehnung im Audit-Log.",
        "WLAN-QR-Code nur mit dem Recht „Passwörter abrufen“, per POST, `no-store`, im Audit-Log; "
        "das Bild wird als data:-Adresse eingebunden, die CSP (`img-src 'self' data:`) bleibt "
        "unverändert.",
        "Klartextanzeige von Geheimnissen: derselbe Abruf wie das Kopieren (POST, CSRF, Recht je "
        "Benutzer, `no-store`, Audit-Log); der Wert liegt nur im Speicher der Seite und wird nach "
        "30 Sekunden entfernt.",
        "Setup-Skript für Zielsysteme: Abruf ohne Anmeldung nur mit einem 256-Bit-Token (HMAC-SHA256 "
        "über Schlüssel-Fingerabdruck und Quelladresse, eigener abgeleiteter Schlüssel, zeitkonstanter "
        "Vergleich); nach dem Schlüsselwechsel oder bei anderer Quelladresse ungültig. Das Skript "
        "enthält nur den öffentlichen Schlüssel. Da das Zielsystem die interne CA nicht kennt, "
        "prüft der Befehl das Skript gegen den SHA-256-Wert, den nur ein angemeldeter Admin sieht; "
        "das Skript fragt vor jeder Änderung nach.",
        "Berichtsvorschau: nur für diese Antwort `object-src 'self'` (PDF-Betrachter des Browsers), "
        "weiterhin `frame-ancestors 'none'` und nosniff.",
        "Quellen: Fingerabdruck wird vor dem Senden des Tokens geprüft; Adressprüfung gegen "
        "Loopback, Link-Local, Multicast; Größen- und Zeitlimits.",
        "Ausgaben: Markdown ohne HTML/Bilder, Links nur http(s); PDF-Texte maskiert.",
        "Dateien: Berichte nur im Berichtsverzeichnis, geprüfte Dateinamen; Wiederherstellung "
        "lehnt Archive mit Links oder unsicheren Pfaden ab.",
        "Updates: Die API legt nur einen Auftrag mit Versionsnummer ab. Der Root-Updater "
        "(nexora-update.service) liest Repository und Grenzen aus der root-eigenen Konfiguration, "
        "lädt das Release selbst, prüft die SHA-256-Summe des Pakets und jeder enthaltenen Datei, "
        "entpackt sicher (keine Links, keine Pfade außerhalb) und startet update.sh. Kein Downgrade. "
        "Der GitHub-Token ist verschlüsselt gespeichert, wird nie angezeigt oder protokolliert und "
        "nur an api.github.com gesendet; Weiterleitungen nur zu GitHub-Download-Hosts.",
        "Betrieb: getrennte Systembenutzer und DB-Rollen, systemd-Härtung (ProtectSystem=strict, "
        "leere Capabilities, Syscall-Filter, eingeschränkte Adressfamilien), Audit-Log append-only.",
    ])
    p("Durchgeführte Prüfungen je Version: `docs/sicherheitspruefung-0.2.0.md` bis "
      "`-1.2.0.md` (ASVS-orientiert, mit Schweregrad, Maßnahme und Test). "
      "Abhängigkeiten am 18.12.2026: pip-audit ohne bekannte Schwachstellen, npm audit 0.")
    h2("Restrisiken (akzeptiert bzw. vom Betreiber zu beachten)")
    bullets([
        "SNMP v2c und Home Assistant über HTTP übertragen Zugangsdaten im Klartext – v3 bzw. HTTPS nutzen.",
        "Ein Netzwerkscan kann von IDS/IPS als Angriff gewertet werden.",
        "Freitextfelder können nicht jedes Passwort erkennen; Passwörter gehören in das "
        "verschlüsselte Passwortfeld.",
        "Wer das Recht „Passwörter abrufen“ hat und eine offene Sitzung hinterlässt, ermöglicht "
        "Dritten das Kopieren; Sitzungen laufen nach 30 Minuten Inaktivität ab.",
        "Berichte und Sicherungen enthalten Aufbau und Adressen des Netzes und sind vertraulich zu behandeln.",
        "Updates vertrauen GitHub und dem Konto, das Releases veröffentlicht (TLS + Prüfsummen "
        "aus demselben Release, keine eigene Signatur). Für das GitHub-Konto Zwei-Faktor-Anmeldung "
        "nutzen und den Token auf dieses eine Repository mit „Contents: Read-only“ beschränken.",
        "Das Notfallarchiv ist so stark wie seine Passphrase; ein langer Satz aus mehreren Wörtern "
        "ist empfohlen. Entpackte Dateien liegen beim Benutzer im Klartext.",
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
        ["Update (Skript)", "Erfolg, Installationsfehler, API aus, falsche Version (Rollback)", RESULTS["update"]],
        ["Update (GitHub)", "in den Backend-Tests: GitHub-Client, Prüf-Job, API, Root-Updater mit "
                            "falscher Prüfsumme, manipuliertem Paket, Pfad-Tricks, Verknüpfung als "
                            "Auftrag, Downgrade; zusätzlich mit dem echten 1.1.0-Paket", "bestanden"],
        ["Notfallexport", "7z-Schreiber gegen py7zr und echtes 7-Zip (p7zip): Inhalt, Dateinamen "
                          "verschlüsselt, falsche Passphrase; API: Rechte, Anmeldepasswort, "
                          "Passphrasen-Regeln, Inhalt des Archivs, Audit ohne Klartext", "bestanden"],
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
        "Update per Klick bis zum Ende auf einem echten System (systemd-Path-Unit, update.sh); "
        "geprüft wurden der Updater mit echtem Paket und nachgebildetem GitHub sowie die Abfrage "
        "gegen das echte GitHub. Der Release-Workflow lief noch nicht auf GitHub.",
        "Anbindung der realen Proxmox-, PBS-, OPNsense-, Home-Assistant- und SNMP-Geräte des Betreibers.",
        "Die Topologie-Karte (Seitenleiste, PNG-Export), die PDF-Vorschau, Desktop- und Handyansicht "
        "(390 px) sowie das dunkle Design wurden in Chrome mit Beispieldaten von Hand geprüft, "
        "nicht automatisiert (jsdom hat kein Canvas). Für 1.2 zusätzlich in Chrome: Standorte, "
        "Netzfelder, Einträge aller Art, Vorlagen-Editor, WLAN-QR-Code, Übersicht mit „Wichtig“ "
        "und Ablaufwarnungen sowie der Notfallexport bis zum Entpacken mit 7-Zip.",
        "Öffnen des Notfallarchivs mit 7-Zip unter Windows und Keka unter macOS.",
    ])

    # 16 --------------------------------------------------------------
    h1("16 Update- und Wartungshinweise")
    table([
        ["Aufgabe", "Vorgehen"],
        ["Aktualisieren", "Verwaltung › System › Updates › „Update auf X installieren“ (prüft "
                          "täglich selbst) oder von Hand: Release entpacken, `sudo ./update.sh`"],
        ["Release veröffentlichen", "Version in backend/pyproject.toml und frontend/package.json "
                                    "erhöhen, CHANGELOG.md ergänzen, auf GitHub „Draft a new release“ "
                                    "mit Tag vX.Y.Z veröffentlichen; der Workflow „Release“ hängt "
                                    "das Paket an"],
        ["Update-Protokoll", "Oberfläche oder `/var/lib/nexora-update/update.log`, "
                             "`journalctl -u nexora-update`"],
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
        "Passwörter der Zugänge lassen sich mit dem Recht „Passwörter abrufen“ kopieren oder 30 "
        "Sekunden im Klartext anzeigen; die Zwischenablage leert Nexora nicht selbst.",
        "Der Befehl für Zielsysteme setzt `curl` auf dem Zielsystem voraus und prüft dessen TLS-"
        "Zertifikat nicht (Integrität über den SHA-256-Wert). Der PNG-Export des WLAN-QR-Codes "
        "ist nur von Hand in Chrome geprüft, nicht automatisiert.",
        "Topologie-Karte bei sehr großen Netzen (> 1 000 Knoten) unübersichtlich; Filter nutzen. "
        "Der Bildexport ist nur als PNG möglich.",
        "Die Statusampel beruht auf dem letzten Lebenszeichen aus Discovery, SSH oder SNMP; Geräte "
        "ohne diese Quellen bleiben „unbekannt“. Ein aktiver Erreichbarkeitstest (Ping) folgt nicht.",
        "Sehr lange Einzelwerte werden im PDF nach 1 200 Zeichen gekürzt; bei Hosts mit mehr als 40 "
        "Gästen nennt der Steckbrief die ersten 40.",
        "Updates nur aus GitHub-Releases mit angehängtem Paket; keine Vorabversionen, kein "
        "Downgrade über die Oberfläche (dafür manuelles Rollback, Kapitel 16).",
        "Patch-Management (Updates einspielen, Neustarts) folgt in Version 2.x.",
        "Vorlagen: Der Typ eines Felds lässt sich nicht ändern, solange es Einträge gibt; "
        "entfernte Auswahlwerte bleiben in bestehenden Einträgen sichtbar, bis sie bearbeitet "
        "werden. Kein Import aus Word oder anderen Werkzeugen.",
        "Portweiterleitungen und Sicherungsjobs werden nicht aus OPNsense bzw. PBS gelesen, "
        "sondern im Eintrag „Internetzugang“ bzw. „Sicherungskonzept“ von Hand gepflegt.",
        "Ablaufwarnungen erscheinen in der Übersicht; eine Benachrichtigung per E-Mail folgt nicht.",
    ])

    # Changelog ------------------------------------------------------
    h1("Changelog")
    text = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    for line in text.splitlines():
        if line.startswith("Version "):
            flow.append(Paragraph(escape(line), S["h2"]))
            flow.append(HRFlowable(width="100%", thickness=0.5, color=RULE, spaceAfter=4))
        elif line.startswith("- "):
            flow.append(Paragraph(md(line[2:]), S["bullet"], bulletText="•"))


def title_page(canvas: Any, document: Any) -> None:
    width, height = A4
    canvas.saveState()
    # Dunkle Fläche oben mit dezentem Netz-Motiv (Knoten und Verbindungen)
    canvas.setFillColor(CODE_BG)
    canvas.rect(0, height * 0.42, width, height * 0.58, stroke=0, fill=1)
    canvas.setStrokeColor(colors.HexColor("#1e3a4c"))
    canvas.setLineWidth(0.8)
    nodes = [(0.62, 0.90), (0.78, 0.82), (0.90, 0.93), (0.70, 0.70), (0.88, 0.66),
             (0.55, 0.60), (0.95, 0.78), (0.80, 0.53)]
    edges = [(0, 1), (1, 2), (1, 3), (3, 4), (3, 5), (2, 6), (4, 6), (4, 7), (0, 5)]
    for a, b in edges:
        canvas.line(nodes[a][0] * width, nodes[a][1] * height, nodes[b][0] * width,
                    nodes[b][1] * height)
    for i, (x, y) in enumerate(nodes):
        canvas.setFillColor(ACCENT if i % 3 else colors.HexColor("#22d3ee"))
        canvas.circle(x * width, y * height, 4.5 if i % 3 else 6, stroke=0, fill=1)
    # Titel mit Logo (ein „N“ aus vier verbundenen Knoten, wie in der Oberfläche)
    left = 22 * mm
    size = 16 * mm
    lx, ly = left, height * 0.42 + 104 * mm
    canvas.setFillColor(ACCENT)
    canvas.roundRect(lx, ly, size, size, 4 * mm, stroke=0, fill=1)
    u = size / 32

    def pt(x: float, y: float) -> tuple[float, float]:
        return lx + x * u, ly + (32 - y) * u

    canvas.setStrokeColor(colors.white)
    canvas.setLineWidth(2.4 * u)
    canvas.setLineCap(1)
    canvas.setLineJoin(1)
    path = canvas.beginPath()
    path.moveTo(*pt(10, 22))
    for x, y in ((10, 10), (22, 22), (22, 10)):
        path.lineTo(*pt(x, y))
    canvas.drawPath(path, stroke=1, fill=0)
    for (x, y), color in (((10, 22), "#67e8f9"), ((10, 10), "#ffffff"), ((22, 22), "#ffffff"),
                          ((22, 10), "#67e8f9")):
        canvas.setFillColor(colors.HexColor(color))
        canvas.circle(*pt(x, y), 2.7 * u, stroke=0, fill=1)
    canvas.setFillColor(colors.HexColor("#67e8f9"))
    canvas.setFont(BOLD, 10)
    canvas.drawString(left, height * 0.42 + 92 * mm, "TECHNISCHE DOKUMENTATION")
    canvas.setFillColor(colors.white)
    canvas.setFont(BOLD, 48)
    canvas.drawString(left, height * 0.42 + 70 * mm, "Nexora")
    canvas.setFont(FONT, 14)
    canvas.setFillColor(colors.HexColor("#cbd5e1"))
    canvas.drawString(left, height * 0.42 + 58 * mm, "Selbst gehostete Dokumentationsplattform")
    canvas.drawString(left, height * 0.42 + 51 * mm, "für das Homelab")
    # Versionsplakette
    canvas.setFillColor(ACCENT)
    canvas.roundRect(left, height * 0.42 + 24 * mm, 40 * mm, 11 * mm, 5.5 * mm, stroke=0, fill=1)
    canvas.setFillColor(colors.white)
    canvas.setFont(BOLD, 11)
    canvas.drawCentredString(left + 20 * mm, height * 0.42 + 27.6 * mm, f"Version {__version__}")
    # Unterer Teil: Inhaltspunkte
    canvas.setFillColor(INK)
    canvas.setFont(BOLD, 11)
    canvas.drawString(left, height * 0.42 - 22 * mm, "Inhalt dieses Dokuments")
    canvas.setFont(FONT, 10)
    canvas.setFillColor(MUTED)
    lines = [
        "Funktionen, Architektur und Datenmodell",
        "Installation, Konfiguration und Bedienung",
        "Sicherheitskonzept, Tests und Wartung",
        "Bekannte Einschränkungen und Changelog",
    ]
    for i, line in enumerate(lines):
        y = height * 0.42 - 32 * mm - i * 7 * mm
        canvas.setFillColor(ACCENT)
        canvas.rect(left, y + 1, 2.2 * mm, 2.2 * mm, stroke=0, fill=1)
        canvas.setFillColor(MUTED)
        canvas.drawString(left + 6 * mm, y, line)
    canvas.setStrokeColor(RULE)
    canvas.setLineWidth(0.5)
    canvas.line(left, 22 * mm, width - left, 22 * mm)
    canvas.setFont(FONT, 8.5)
    canvas.drawString(left, 16 * mm, f"Stand {date.today():%d.%m.%Y}")
    canvas.drawRightString(width - left, 16 * mm, "nexora · Release " + __version__)
    canvas.restoreState()


def page(canvas: Any, document: Any) -> None:
    width, _ = A4
    canvas.saveState()
    # Kopfzeile: Akzentmarke, Produkt, aktuelles Kapitel
    top = A4[1] - 11 * mm
    canvas.setFillColor(ACCENT)
    canvas.rect(document.leftMargin, top - 0.5, 6 * mm, 2.2, stroke=0, fill=1)
    canvas.setFont(BOLD, 7.5)
    canvas.setFillColor(INK)
    canvas.drawString(document.leftMargin + 8 * mm, top - 1, "NEXORA")
    canvas.setFont(FONT, 7.5)
    canvas.setFillColor(MUTED)
    chapter = document.chapter_for(document.page) or "Inhalt"
    if chapter:
        canvas.drawRightString(width - document.rightMargin, top - 1, chapter)
    # Fußzeile
    canvas.setStrokeColor(RULE)
    canvas.setLineWidth(0.4)
    canvas.line(document.leftMargin, 13 * mm, width - document.rightMargin, 13 * mm)
    canvas.drawString(document.leftMargin, 9 * mm, f"Technische Dokumentation · Version {__version__}")
    canvas.setFont(BOLD, 8)
    canvas.setFillColor(ACCENT_DARK)
    canvas.drawRightString(width - document.rightMargin, 9 * mm, str(document.page))
    canvas.restoreState()


def main() -> int:
    build()
    doc = Doc(str(OUT), pagesize=A4, leftMargin=20 * mm, rightMargin=20 * mm, topMargin=20 * mm,
              bottomMargin=20 * mm, title=f"Nexora {__version__} – Dokumentation", author="Nexora")
    doc.multiBuild(flow, onFirstPage=title_page, onLaterPages=page)
    print(f"{OUT} geschrieben")
    return 0


if __name__ == "__main__":
    sys.exit(main())
