"""Erzeugt den PDF-Bericht mit ReportLab.

Alle Texte aus der Datenbank werden für ReportLab maskiert (Paragraph versteht eine
eigene Auszeichnungssprache); Markdown wird nur vereinfacht umgesetzt.
"""

from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (
    KeepTogether,
    PageBreak,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

from nexora import __version__
from nexora.reports.data import AssetSection, ReportData

FONT_DIRS = (Path("/usr/share/fonts/truetype/dejavu"),)
ACCENT = colors.HexColor("#0369a1")
GRID = colors.HexColor("#cbd5e1")
MUTED = colors.HexColor("#475569")


def _register_fonts() -> tuple[str, str, bool]:
    """DejaVu (volle Unicode-Abdeckung), sonst die PDF-Standardschrift."""
    for directory in FONT_DIRS:
        regular, bold = directory / "DejaVuSans.ttf", directory / "DejaVuSans-Bold.ttf"
        if regular.is_file() and bold.is_file():
            if "NexoraSans" not in pdfmetrics.getRegisteredFontNames():
                pdfmetrics.registerFont(TTFont("NexoraSans", str(regular)))
                pdfmetrics.registerFont(TTFont("NexoraSans-Bold", str(bold)))
            return "NexoraSans", "NexoraSans-Bold", True
    return "Helvetica", "Helvetica-Bold", False


FONT, BOLD, UNICODE = _register_fonts()
_REPLACE = {"↔": "<->", "→": "->", "›": ">", "—": "-", "…": "..."}


def text(value: Any) -> str:
    """Maskiert für Paragraph; ohne Unicode-Schrift nur Zeichen aus cp1252."""
    raw = str(value)
    if not UNICODE:
        for old, new in _REPLACE.items():
            raw = raw.replace(old, new)
        raw = raw.encode("cp1252", "replace").decode("cp1252")
    return escape(raw)


def _styles() -> dict[str, ParagraphStyle]:
    base = ParagraphStyle("base", fontName=FONT, fontSize=9.5, leading=12.5, alignment=TA_LEFT)
    return {
        "body": base,
        "small": ParagraphStyle("small", parent=base, fontSize=8, leading=10, textColor=MUTED),
        "cell": ParagraphStyle("cell", parent=base, fontSize=8.5, leading=10.5),
        "cellb": ParagraphStyle("cellb", parent=base, fontName=BOLD, fontSize=8.5, leading=10.5),
        "title": ParagraphStyle("title", parent=base, fontName=BOLD, fontSize=26, leading=32),
        "subtitle": ParagraphStyle(
            "subtitle", parent=base, fontSize=12, leading=16, textColor=MUTED
        ),
        "h1": ParagraphStyle(
            "h1",
            parent=base,
            fontName=BOLD,
            fontSize=16,
            leading=20,
            spaceBefore=6,
            spaceAfter=8,
            textColor=ACCENT,
        ),
        "h2": ParagraphStyle(
            "h2",
            parent=base,
            fontName=BOLD,
            fontSize=12.5,
            leading=16,
            spaceBefore=10,
            spaceAfter=4,
        ),
        "h3": ParagraphStyle(
            "h3", parent=base, fontName=BOLD, fontSize=10, leading=13, spaceBefore=6, spaceAfter=2
        ),
        "bullet": ParagraphStyle("bullet", parent=base, leftIndent=12, bulletIndent=2),
        "code": ParagraphStyle(
            "code",
            parent=base,
            fontName="Courier",
            fontSize=8,
            leading=10,
            backColor=colors.HexColor("#f1f5f9"),
        ),
    }


S = _styles()


def _table(rows: list[list[Any]], widths: list[float], header: bool = True) -> Table:
    cells = [
        [
            c
            if not isinstance(c, str)
            else Paragraph(text(c), S["cellb" if header and i == 0 else "cell"])
            for c in row
        ]
        for i, row in enumerate(rows)
    ]
    table = Table(cells, colWidths=widths, repeatRows=1 if header else 0)
    style = [
        ("GRID", (0, 0), (-1, -1), 0.4, GRID),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (-1, -1), 4),
        ("RIGHTPADDING", (0, 0), (-1, -1), 4),
    ]
    if header:
        style.append(("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#e2e8f0")))
    table.setStyle(TableStyle(style))
    return table


def _pairs(rows: list[tuple[str, str]], width: float) -> Table:
    data = [[Paragraph(text(k), S["cellb"]), Paragraph(text(v), S["cell"])] for k, v in rows]
    table = Table(data, colWidths=[width * 0.3, width * 0.7])
    table.setStyle(
        TableStyle(
            [
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LINEBELOW", (0, 0), (-1, -1), 0.3, GRID),
                ("LEFTPADDING", (0, 0), (-1, -1), 2),
            ]
        )
    )
    return table


_INLINE = [
    (re.compile(r"\*\*(.+?)\*\*"), r"<b>\1</b>"),
    (re.compile(r"(?<![\w*])\*(?!\s)(.+?)(?<!\s)\*(?![\w*])"), r"<i>\1</i>"),
    (re.compile(r"`([^`]+)`"), r'<font face="Courier">\1</font>'),
    (re.compile(r"\[([^\]]+)\]\(([^)\s]+)\)"), r"\1 (\2)"),
]


def _inline(line: str) -> str:
    result = text(line)
    for pattern, repl in _INLINE:
        result = pattern.sub(repl, result)
    return result


def markdown(source: str) -> list[Any]:
    """Vereinfachtes Markdown: Überschriften, Listen, Codeblöcke, Absätze, Tabellenzeilen."""
    flow: list[Any] = []
    paragraph: list[str] = []
    code: list[str] | None = None

    def flush() -> None:
        if paragraph:
            flow.append(Paragraph(_inline(" ".join(paragraph)), S["body"]))
            paragraph.clear()

    for raw in source.splitlines():
        line = raw.rstrip()
        if line.strip().startswith("```"):
            if code is None:
                flush()
                code = []
            else:
                flow.append(Paragraph("<br/>".join(text(c) for c in code) or " ", S["code"]))
                code = None
            continue
        if code is not None:
            code.append(line)
            continue
        stripped = line.strip()
        heading = re.match(r"^(#{1,6})\s+(.*)$", stripped)
        bullet = re.match(r"^([-*+]|\d+[.)])\s+(.*)$", stripped)
        if not stripped:
            flush()
        elif heading:
            flush()
            flow.append(Paragraph(_inline(heading.group(2)), S["h3"]))
        elif bullet:
            flush()
            marker = "•" if not bullet.group(1)[0].isdigit() else bullet.group(1)
            flow.append(Paragraph(_inline(bullet.group(2)), S["bullet"], bulletText=marker))
        elif re.match(r"^\|?\s*:?-{3,}", stripped):
            continue  # Trennzeile einer Tabelle
        elif stripped.startswith("|"):
            flush()
            cells = [c.strip() for c in stripped.strip("|").split("|")]
            flow.append(Paragraph(_inline("  |  ".join(cells)), S["body"]))
        else:
            paragraph.append(stripped)
    flush()
    if code is not None:
        flow.append(Paragraph("<br/>".join(text(c) for c in code) or " ", S["code"]))
    return flow


def _asset(section: AssetSection, width: float, detailed: bool) -> list[Any]:
    flow: list[Any] = [Paragraph(text(section.name), S["h2"])]
    rows = [("Typ", section.type_label), ("Status", section.status)]
    if section.hostname:
        rows.append(("Hostname", section.hostname))
    if section.parent:
        rows.append(("Läuft auf", section.parent))
    if section.children:
        rows.append(("Gäste / Geräte", ", ".join(section.children)))
    net = section.network
    if net.get("primary_address"):
        rows.append(("Adresse", f"{net['primary_address']} ({net.get('interface') or '–'})"))
    if net.get("subnet_mask"):
        rows.append(("Subnetzmaske", str(net["subnet_mask"])))
    if net.get("gateway"):
        rows.append(("Gateway", str(net["gateway"])))
    if net.get("dns_servers"):
        rows.append(("DNS", ", ".join(map(str, net["dns_servers"]))))
    if section.location:
        rows.append(("Standort", section.location))
    if section.manufacturer_model:
        rows.append(("Hersteller / Modell", section.manufacturer_model))
    if section.tags:
        rows.append(("Tags", ", ".join(section.tags)))
    if section.description:
        rows.append(("Beschreibung", section.description))
    rows.extend(section.facts)
    flow.append(_pairs(rows, width))
    if detailed and section.interfaces:
        flow.append(Paragraph("Schnittstellen", S["h3"]))
        flow.append(
            _table(
                [["Name", "MAC / VLAN", "Adressen"], *map(list, section.interfaces)],
                [width * 0.2, width * 0.4, width * 0.4],
            )
        )
    if section.services:
        flow.append(Paragraph("Dienste", S["h3"]))
        flow.append(_pairs(section.services, width))
    if section.access:
        flow.append(Paragraph("Zugänge (Passwörter sind nie im Bericht)", S["h3"]))
        flow.append(_pairs(section.access, width))
    if section.doc:
        flow.append(Paragraph("Dokumentation", S["h3"]))
        flow.extend(markdown(section.doc))
    return flow


def render(data: ReportData, target: Path, *, generated_at: datetime, detailed: bool) -> None:
    doc = SimpleDocTemplate(
        str(target),
        pagesize=A4,
        leftMargin=18 * mm,
        rightMargin=18 * mm,
        topMargin=18 * mm,
        bottomMargin=18 * mm,
        title=f"Nexora – {data.title}",
        author="Nexora",
        creator=f"Nexora {__version__}",
    )
    width = doc.width
    stamp = generated_at.strftime("%d.%m.%Y %H:%M")

    def decorate(canvas: Any, document: Any) -> None:
        canvas.saveState()
        canvas.setFont(FONT, 7.5)
        canvas.setFillColor(MUTED)
        canvas.drawString(
            document.leftMargin,
            10 * mm,
            f"Nexora · {data.title} · Stand {stamp}"
            if UNICODE
            else f"Nexora - {data.title} - Stand {stamp}",
        )
        canvas.drawRightString(A4[0] - document.rightMargin, 10 * mm, f"Seite {document.page}")
        canvas.restoreState()

    flow: list[Any] = [
        Spacer(1, 50 * mm),
        Paragraph("Nexora", S["subtitle"]),
        Paragraph(text(data.title), S["title"]),
        Spacer(1, 6 * mm),
        Paragraph(text(f"Stand: {stamp} · Nexora {__version__}"), S["subtitle"]),
        Spacer(1, 4 * mm),
        Paragraph(
            "Vertraulich: enthält Aufbau, Adressen und Zugangsverweise des Netzes. "
            "Passwörter sind nicht enthalten.",
            S["small"],
        ),
        PageBreak(),
    ]
    if data.counts:
        flow.append(Paragraph("Überblick", S["h1"]))
        flow.append(
            _table(
                [["Art", "Anzahl"], *[[k, str(v)] for k, v in data.counts]],
                [width * 0.7, width * 0.3],
            )
        )
    if data.warnings:
        flow.append(Paragraph("Hinweise", S["h1" if not data.counts else "h2"]))
        flow.append(
            _table(
                [
                    ["Stufe", "Hinweis"],
                    *[["Kritisch" if s == "critical" else "Warnung", m] for s, m in data.warnings],
                ],
                [width * 0.15, width * 0.85],
            )
        )
    if data.networks:
        flow.append(Paragraph("Netze", S["h2"]))
        flow.append(
            _table(
                [["Name", "Netz", "VLAN", "Gateway"], *map(list, data.networks)],
                [width * 0.35, width * 0.25, width * 0.1, width * 0.3],
            )
        )
    if data.edges:
        flow.append(Paragraph("Verbindungen (Topologie)", S["h2"]))
        flow.append(
            _table(
                [["Verbindung", "Art", "Details"], *map(list, data.edges)],
                [width * 0.45, width * 0.15, width * 0.4],
            )
        )
    if data.general_access:
        flow.append(Paragraph("Allgemeine Zugänge (ohne Passwörter)", S["h2"]))
        flow.append(_pairs(data.general_access, width))
    if len(flow) > 8:
        flow.append(PageBreak())
    if not detailed:
        flow.append(Paragraph("Assets", S["h1"]))
    current_type = None
    for section in data.assets:
        if not detailed and section.type_label != current_type:
            current_type = section.type_label
            flow.append(Paragraph(text(current_type), S["h3"]))
        parts = _asset(section, width, detailed=detailed or len(data.assets) <= 30)
        flow.append(KeepTogether(parts[:2]))
        flow.extend(parts[2:])
        flow.append(Spacer(1, 4 * mm))
    if not data.assets:
        flow.append(Paragraph("Noch keine Assets erfasst.", S["body"]))
    doc.build(flow, onFirstPage=lambda c, d: None, onLaterPages=decorate)
