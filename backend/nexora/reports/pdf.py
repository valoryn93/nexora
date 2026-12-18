"""Erzeugt den PDF-Bericht mit ReportLab.

Alle Texte aus der Datenbank werden für ReportLab maskiert (Paragraph versteht eine
eigene Auszeichnungssprache); Markdown wird nur vereinfacht umgesetzt.
"""

from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path
from typing import Any, BinaryIO
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT, TA_RIGHT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (
    BaseDocTemplate,
    Frame,
    KeepTogether,
    NextPageTemplate,
    PageBreak,
    PageTemplate,
    Paragraph,
    Spacer,
    Table,
    TableStyle,
)
from reportlab.platypus.tableofcontents import TableOfContents

from nexora import __version__
from nexora.reports.data import AssetSection, RecordSection, ReportData

FONT_DIRS = (Path("/usr/share/fonts/truetype/dejavu"),)
ACCENT = colors.HexColor("#0369a1")
GRID = colors.HexColor("#cbd5e1")
MUTED = colors.HexColor("#475569")
INK_DARK = colors.HexColor("#0f172a")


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
            keepWithNext=1,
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
            keepWithNext=1,
            fontName=BOLD,
            fontSize=12.5,
            leading=16,
            spaceBefore=10,
            spaceAfter=4,
        ),
        "h3": ParagraphStyle(
            "h3",
            parent=base,
            keepWithNext=1,
            fontName=BOLD,
            fontSize=10,
            leading=13,
            spaceBefore=6,
            spaceAfter=2,
        ),
        "cellh": ParagraphStyle(
            "cellh", parent=base, fontName=BOLD, fontSize=8.5, leading=10.5, textColor=INK_DARK
        ),
        "cellg": ParagraphStyle(
            "cellg", parent=base, fontName=BOLD, fontSize=9, leading=11, textColor=ACCENT
        ),
        "label": ParagraphStyle("label", parent=base, fontSize=7.5, leading=10, textColor=MUTED),
        "kpi": ParagraphStyle("kpi", parent=base, fontName=BOLD, fontSize=17, leading=21),
        "kpis": ParagraphStyle("kpis", parent=base, fontName=BOLD, fontSize=11, leading=14),
        "assetname": ParagraphStyle(
            "assetname",
            parent=base,
            fontName=BOLD,
            fontSize=12,
            leading=15,
            textColor=colors.white,
        ),
        "assettype": ParagraphStyle(
            "assettype",
            parent=base,
            fontSize=8.5,
            leading=11,
            alignment=TA_RIGHT,
            textColor=colors.HexColor("#a5f3fc"),
        ),
        "toc0": ParagraphStyle("toc0", parent=base, fontName=BOLD, fontSize=10, leading=15),
        "toc1": ParagraphStyle(
            "toc1", parent=base, fontSize=9, leading=12.5, leftIndent=12, textColor=MUTED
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


# ------------------------------------------------------------------ Bausteine

ZEBRA = colors.HexColor("#f8fafc")
HEAD_BG = colors.HexColor("#e2e8f0")
INK = colors.HexColor("#0f172a")
TEAL = colors.HexColor("#0e7490")
CYAN = colors.HexColor("#67e8f9")
SEVERITY = {
    "critical": (colors.HexColor("#fee2e2"), colors.HexColor("#991b1b"), "Kritisch"),
    "warning": (colors.HexColor("#fef3c7"), colors.HexColor("#92400e"), "Warnung"),
}


class Heading(Paragraph):  # type: ignore[misc]  # ReportLab ohne Typen
    """Überschrift, die im Inhaltsverzeichnis erscheint (Ebene 0 oder 1)."""

    def __init__(self, title: str, level: int) -> None:
        super().__init__(text(title), S["h1" if level == 0 else "h2"])
        self.toc_level = level
        self.toc_text = title


MAX_CELL = 1200


def _clip(value: str) -> str:
    """Tabellenzellen können nicht über Seiten umbrechen – sehr lange Werte werden gekürzt."""
    return value if len(value) <= MAX_CELL else value[:MAX_CELL] + " … (gekürzt)"


def _cards(items: list[tuple[str, str]], width: float) -> Table:
    """Reihe von Kennzahl-Kacheln (Wert groß, Bezeichnung klein)."""
    style_name = "kpi" if all(len(v) <= 6 for _, v in items) else "kpis"
    cells = [
        [Paragraph(text(value), S[style_name]), Paragraph(text(label), S["small"])]
        for label, value in items
    ]
    table = Table([cells], colWidths=[width / len(items)] * len(items))
    style: list[Any] = [
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (-1, -1), 8),
        ("TOPPADDING", (0, 0), (-1, -1), 6),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 8),
    ]
    for i in range(len(items)):
        style += [
            ("BACKGROUND", (i, 0), (i, 0), ZEBRA),
            ("LINEABOVE", (i, 0), (i, 0), 2, TEAL),
        ]
    table.setStyle(TableStyle(style))
    return table


def _table(
    rows: list[list[Any]],
    widths: list[float],
    *,
    groups: dict[int, str] | None = None,
    extra: list[Any] | None = None,
) -> Table:
    """Tabelle mit Kopfzeile, Zebrastreifen und optionalen Gruppenzeilen (Index → Titel)."""
    data: list[list[Any]] = [
        [Paragraph(text(c), S["cellh"]) for c in rows[0]],
    ]
    style: list[Any] = [
        ("BACKGROUND", (0, 0), (-1, 0), HEAD_BG),
        ("LINEBELOW", (0, 0), (-1, 0), 0.8, TEAL),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (-1, -1), 5),
        ("RIGHTPADDING", (0, 0), (-1, -1), 5),
        ("TOPPADDING", (0, 0), (-1, -1), 3),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
    ]
    stripe = 0
    for index, row in enumerate(rows[1:]):
        if groups and index in groups:
            data.append([Paragraph(text(groups[index]), S["cellg"])] + [""] * (len(row) - 1))
            r = len(data) - 1
            style += [("SPAN", (0, r), (-1, r)), ("TOPPADDING", (0, r), (-1, r), 7)]
            stripe = 0
        data.append(
            [c if not isinstance(c, str) else Paragraph(text(_clip(c)), S["cell"]) for c in row]
        )
        r = len(data) - 1
        if stripe % 2:
            style.append(("BACKGROUND", (0, r), (-1, r), ZEBRA))
        style.append(("LINEBELOW", (0, r), (-1, r), 0.25, GRID))
        stripe += 1
    table = Table(data, colWidths=widths, repeatRows=1)
    table.setStyle(TableStyle(style + (extra or [])))
    return table


def _facts(rows: list[tuple[str, str]], width: float) -> Table:
    """Eigenschaften in zwei Spalten (Bezeichnung über dem Wert) – kompakt und gut lesbar."""
    cells = [
        [Paragraph(text(label), S["label"]), Paragraph(text(_clip(value)), S["cell"])]
        for label, value in rows
    ]
    half = (len(cells) + 1) // 2
    left, right = cells[:half], cells[half:]
    data = []
    for i in range(half):
        data.append([left[i][0], left[i][1], *(right[i] if i < len(right) else ["", ""])])
    table = Table(data, colWidths=[width * 0.16, width * 0.34, width * 0.16, width * 0.34])
    table.setStyle(
        TableStyle(
            [
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LINEBELOW", (0, 0), (-1, -1), 0.25, GRID),
                ("LEFTPADDING", (0, 0), (-1, -1), 3),
                ("TOPPADDING", (0, 0), (-1, -1), 3),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
            ]
        )
    )
    return table


def _warnings(items: list[tuple[str, str]], width: float) -> Table:
    rows: list[list[Any]] = [["Stufe", "Hinweis"]]
    extra: list[Any] = []
    for i, (severity, message) in enumerate(items, start=1):
        bg, fg, label = SEVERITY.get(severity, SEVERITY["warning"])
        rows.append(
            [
                Paragraph(f'<font color="#{fg.hexval()[2:]}"><b>{label}</b></font>', S["cell"]),
                message,
            ]
        )
        extra.append(("BACKGROUND", (0, i), (0, i), bg))
    return _table(rows, [width * 0.14, width * 0.86], extra=extra)


def _asset(section: AssetSection, width: float, emergency: bool = False) -> list[Any]:
    """Steckbrief eines Assets: Kopfbalken, Eigenschaften, Schnittstellen, Dienste, Doku."""
    header = Table(
        [
            [
                Paragraph(text(section.name), S["assetname"]),
                Paragraph(text(f"{section.type_label} · {section.status}"), S["assettype"]),
            ]
        ],
        colWidths=[width * 0.62, width * 0.38],
    )
    header.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, -1), INK),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("LEFTPADDING", (0, 0), (-1, -1), 8),
                ("RIGHTPADDING", (0, 0), (-1, -1), 8),
                ("TOPPADDING", (0, 0), (-1, -1), 6),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
                ("LINEBELOW", (0, 0), (-1, -1), 2, TEAL),
            ]
        )
    )
    net = section.network
    rows: list[tuple[str, str]] = []
    if net.get("primary_address"):
        rows.append(("Adresse", f"{net['primary_address']} ({net.get('interface') or '–'})"))
    if net.get("subnet_mask"):
        rows.append(("Subnetzmaske", str(net["subnet_mask"])))
    if net.get("gateway"):
        rows.append(("Gateway", str(net["gateway"])))
    if net.get("dns_servers"):
        rows.append(("DNS", ", ".join(map(str, net["dns_servers"]))))
    if section.role:
        rows.append(("Funktion", section.role))
    if section.os:
        rows.append(("Betriebssystem", section.os))
    if section.hostname:
        rows.append(("Hostname", section.hostname))
    if section.parent:
        rows.append(("Läuft auf", section.parent))
    if section.connected_to:
        rows.append(("Verbunden mit", section.connected_to))
    for label, names in (("Gäste", section.children), ("Angebunden", section.connected)):
        if names:
            shown = ", ".join(names[:40])
            more = len(names) - 40
            rows.append((label, f"{shown} … und {more} weitere" if more > 0 else shown))
    if section.site:
        place = f"{section.site}, {section.location}" if section.location else section.site
        rows.append(("Standort", place))
    elif section.location:
        rows.append(("Ort", section.location))
    if section.manufacturer_model:
        rows.append(("Hersteller / Modell", section.manufacturer_model))
    if section.tags:
        rows.append(("Tags", ", ".join(section.tags)))
    rows.extend((k, v) for k, v in section.facts if k != "Betriebssystem")
    flow: list[Any] = [header, Spacer(1, 2 * mm)]
    if section.description:
        flow.append(Paragraph(text(section.description), S["body"]))
        flow.append(Spacer(1, 1.5 * mm))
    if rows:
        flow.append(_facts(rows, width))
    else:
        flow.append(Paragraph("Keine weiteren Angaben erfasst.", S["body"]))
    head = [KeepTogether(flow)]
    if section.interfaces:
        head.append(Paragraph("Schnittstellen", S["h3"]))
        head.append(
            _table(
                [["Name", "MAC / VLAN / Bridge", "Adressen"], *map(list, section.interfaces)],
                [width * 0.18, width * 0.42, width * 0.40],
            )
        )
    if section.services:
        head.append(Paragraph("Dienste", S["h3"]))
        head.append(
            _table(
                [["Dienst", "Details"], *map(list, section.services)], [width * 0.3, width * 0.7]
            )
        )
    if section.access:
        head.append(
            Paragraph(
                "Zugänge" if emergency else "Zugänge (Passwörter sind nie im Bericht)", S["h3"]
            )
        )
        head.append(
            _table([["Zugang", "Details"], *map(list, section.access)], [width * 0.3, width * 0.7])
        )
    if section.doc:
        head.append(Paragraph("Dokumentation", S["h3"]))
        head.extend(markdown(section.doc))
    return head


def _record(record: RecordSection, width: float) -> list[Any]:
    title = record.title + (f" · {record.site}" if record.site else "")
    if record.pinned:
        title = "Wichtig: " + title
    flow: list[Any] = [Paragraph(text(title), S["h3"])]
    if record.rows:
        flow.append(_facts(record.rows, width))
    for label, content in record.blocks:
        flow.append(Paragraph(text(label), S["small"]))
        flow.extend(markdown(content))
    if not record.rows and not record.blocks:
        flow.append(Paragraph("Keine Angaben erfasst.", S["body"]))
    flow.append(Spacer(1, 3 * mm))
    return flow


def _inventory(data: ReportData, width: float) -> Table:
    rows: list[list[Any]] = [
        ["Name", "Adresse", "Betriebssystem", "Läuft auf / verbunden mit", "Status"]
    ]
    groups: dict[int, str] = {}
    current = None
    for i, section in enumerate(data.assets):
        if section.type_label != current:
            current = section.type_label
            count = sum(1 for s in data.assets if s.type_label == current)
            groups[i] = f"{current} ({count})"
        rows.append(
            [
                section.name,
                str(section.network.get("primary_address") or "–"),
                section.os or "–",
                " · ".join(
                    x
                    for x in (
                        section.parent,
                        f"über {section.connected_to}" if section.connected_to else None,
                    )
                    if x
                )
                or "–",
                section.status,
            ]
        )
    return _table(
        rows,
        [width * 0.28, width * 0.17, width * 0.22, width * 0.20, width * 0.13],
        groups=groups,
    )


def _side_by_side(left: Any, right: Any, width: float) -> Table:
    table = Table([[left, right]], colWidths=[width * 0.49, width * 0.51])
    table.setStyle(
        TableStyle(
            [
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LEFTPADDING", (0, 0), (-1, -1), 0),
                ("RIGHTPADDING", (0, 0), (0, 0), 6),
                ("RIGHTPADDING", (1, 0), (1, 0), 0),
            ]
        )
    )
    return table


# ------------------------------------------------------------------ Dokument


class _Document(BaseDocTemplate):  # type: ignore[misc]  # ReportLab ohne Typen
    def afterFlowable(self, flowable: Any) -> None:  # noqa: N802 - ReportLab-API
        if isinstance(flowable, Heading):
            self.notify("TOCEntry", (flowable.toc_level, flowable.toc_text, self.page))


def _logo(canvas: Any, x: float, y: float, size: float) -> None:
    """Nexora-Logo: ein „N“ aus vier verbundenen Knoten (wie in der Oberfläche)."""
    canvas.setFillColor(TEAL)
    canvas.roundRect(x, y, size, size, size / 4, stroke=0, fill=1)
    u = size / 32

    def pt(px: float, py: float) -> tuple[float, float]:
        return x + px * u, y + (32 - py) * u

    canvas.setStrokeColor(colors.white)
    canvas.setLineWidth(2.4 * u)
    canvas.setLineCap(1)
    canvas.setLineJoin(1)
    path = canvas.beginPath()
    path.moveTo(*pt(10, 22))
    for px, py in ((10, 10), (22, 22), (22, 10)):
        path.lineTo(*pt(px, py))
    canvas.drawPath(path, stroke=1, fill=0)
    for (px, py), color in (
        ((10, 22), CYAN),
        ((10, 10), colors.white),
        ((22, 22), colors.white),
        ((22, 10), CYAN),
    ):
        canvas.setFillColor(color)
        canvas.circle(*pt(px, py), 2.7 * u, stroke=0, fill=1)


def render(
    data: ReportData,
    target: Path | BinaryIO,
    *,
    generated_at: datetime,
    compact: bool = False,
) -> None:
    """Gesamtbericht (vollständig oder Kurzfassung) oder Bericht eines einzelnen Assets."""
    margin = 18 * mm
    doc = _Document(
        str(target) if isinstance(target, Path) else target,
        pagesize=A4,
        leftMargin=margin,
        rightMargin=margin,
        topMargin=22 * mm,
        bottomMargin=18 * mm,
        title=f"Nexora – {data.title}",
        author="Nexora",
        creator=f"Nexora {__version__}",
    )
    width, page_w, page_h = doc.width, A4[0], A4[1]
    stamp = generated_at.strftime("%d.%m.%Y %H:%M")
    single = len(data.assets) == 1 and not data.networks and not data.counts
    sep = " · " if UNICODE else " - "

    def cover(canvas: Any, _doc: Any) -> None:
        canvas.saveState()
        band = page_h * 0.45
        canvas.setFillColor(INK)
        canvas.rect(0, page_h - band, page_w, band, stroke=0, fill=1)
        canvas.setFillColor(TEAL)
        canvas.rect(0, page_h - band - 2.5 * mm, page_w, 2.5 * mm, stroke=0, fill=1)
        _logo(canvas, margin, page_h - 42 * mm, 14 * mm)
        canvas.setFillColor(colors.white)
        canvas.setFont(BOLD, 14)
        canvas.drawString(margin + 18 * mm, page_h - 35 * mm, "Nexora")
        canvas.setFillColor(CYAN)
        canvas.setFont(BOLD, 9)
        canvas.drawString(
            margin,
            page_h - band + 62 * mm,
            "NOTFALLHANDBUCH – STRENG VERTRAULICH" if data.emergency else "BERICHT",
        )
        main, _, sub = data.title.partition(" – ")
        size = 26.0
        while size > 14 and pdfmetrics.stringWidth(main, BOLD, size) > width:
            size -= 1
        canvas.setFillColor(colors.white)
        canvas.setFont(BOLD, size)
        canvas.drawString(margin, page_h - band + 48 * mm, main)
        canvas.setFont(FONT, 11)
        canvas.setFillColor(colors.HexColor("#cbd5e1"))
        line = f"Stand {stamp}{sep}Nexora {__version__}"
        canvas.drawString(margin, page_h - band + 38 * mm, f"{sub}{sep}{line}" if sub else line)
        canvas.restoreState()

    def page(canvas: Any, document: Any) -> None:
        canvas.saveState()
        canvas.setFillColor(TEAL)
        canvas.rect(0, page_h - 6 * mm, page_w, 1.2 * mm, stroke=0, fill=1)
        _logo(canvas, margin, page_h - 15 * mm, 5 * mm)
        canvas.setFont(BOLD, 8)
        canvas.setFillColor(INK)
        canvas.drawString(margin + 7 * mm, page_h - 13.4 * mm, "Nexora")
        canvas.setFont(FONT, 8)
        canvas.setFillColor(MUTED)
        canvas.drawRightString(page_w - margin, page_h - 13.4 * mm, data.title[:70])
        canvas.setStrokeColor(GRID)
        canvas.setLineWidth(0.4)
        canvas.line(margin, 13 * mm, page_w - margin, 13 * mm)
        canvas.setFont(FONT, 7.5)
        if data.emergency:
            footer = f"Stand {stamp}{sep}STRENG VERTRAULICH{sep}enthält Passwörter"
        else:
            footer = f"Stand {stamp}{sep}vertraulich{sep}ohne Passwörter"
        if not UNICODE:
            footer = footer.replace(" · ", " - ").replace("ä", "ae").replace("ö", "oe")
        canvas.drawString(margin, 9 * mm, footer)
        canvas.drawRightString(page_w - margin, 9 * mm, f"Seite {document.page}")
        canvas.restoreState()

    cover_frame = Frame(margin, 18 * mm, width, page_h * 0.55 - 30 * mm, id="cover")
    body_frame = Frame(margin, 18 * mm, width, page_h - 40 * mm, id="body")
    doc.addPageTemplates(
        [
            PageTemplate(id="Cover", frames=[cover_frame], onPage=cover),
            PageTemplate(id="Body", frames=[body_frame], onPage=page),
        ]
    )

    flow: list[Any] = []
    # Titelseite: Eckdaten
    critical = sum(1 for sev, _ in data.warnings if sev == "critical")
    if single:
        section = data.assets[0]
        facts = [
            ("Typ", section.type_label),
            ("Adresse", str(section.network.get("primary_address") or "–")),
            ("Betriebssystem", section.os or "–"),
            ("Hinweise", str(len(data.warnings))),
        ]
    else:
        facts = [
            ("Assets", str(len(data.assets))),
            ("Netze", str(len(data.networks))),
            ("Hinweise", str(len(data.warnings))),
            ("davon kritisch", str(critical)),
        ]
    flow += [Spacer(1, 6 * mm), _cards(facts, width), Spacer(1, 8 * mm)]
    flow.append(
        Paragraph(
            "Streng vertraulich: Dieses Notfallhandbuch enthält alle Passwörter und "
            "Geheimnisse im Klartext. Nur verschlüsselt aufbewahren, nicht unverschlüsselt "
            "speichern oder versenden; ausgedruckt sicher verwahren."
            if data.emergency
            else "Vertraulich: Dieser Bericht beschreibt Aufbau, Adressen und Zugänge des Netzes. "
            "Passwörter sind nie enthalten – sie bleiben verschlüsselt in Nexora.",
            S["small"],
        )
    )
    flow += [NextPageTemplate("Body"), PageBreak()]
    if not single and not compact:
        contents = TableOfContents()
        contents.levelStyles = [S["toc0"], S["toc1"]]
        flow += [Paragraph("Inhalt", S["h1"]), contents, PageBreak()]

    if single:
        if data.warnings:
            flow += [Heading("Hinweise", 0), _warnings(data.warnings, width), Spacer(1, 5 * mm)]
        flow += _asset(data.assets[0], width)
        doc.multiBuild(flow)
        return

    flow.append(Heading("Auf einen Blick", 0))
    if data.counts or data.os_counts:
        left = (
            _table(
                [["Art", "Anzahl"], *[[k, str(v)] for k, v in data.counts]],
                [width * 0.33, width * 0.14],
            )
            if data.counts
            else Spacer(1, 1)
        )
        right = (
            _table(
                [["Betriebssystem", "Anzahl"], *[[k, str(v)] for k, v in data.os_counts]],
                [width * 0.36, width * 0.13],
            )
            if data.os_counts
            else Spacer(1, 1)
        )
        # Nebeneinander nur bei kurzen Tabellen – eine Tabellenzelle kann nicht umbrechen.
        if max(len(data.counts), len(data.os_counts)) <= 18:
            flow.append(_side_by_side(left, right, width))
        else:
            flow += [left, Spacer(1, 4 * mm), right]
    if data.warnings:
        flow += [Heading("Hinweise", 1), _warnings(data.warnings, width)]

    flow += [Heading("Inventar", 0)]
    if data.assets:
        flow.append(_inventory(data, width))
    else:
        flow.append(Paragraph("Noch keine Assets erfasst.", S["body"]))

    if data.sites:
        flow += [
            Heading("Standorte", 1),
            _table(
                [["Standort", "Adresse", "Umfang"], *map(list, data.sites)],
                [width * 0.25, width * 0.45, width * 0.3],
            ),
        ]

    pinned = [r for r in data.records if r.pinned]
    if pinned:
        flow.append(Heading("Wichtig", 0))
        for record in pinned:
            flow += _record(record, width)

    if data.networks or data.edges:
        flow.append(Heading("Netze und Verbindungen", 0))
    if data.networks:
        flow += [
            Heading("Netze", 1),
            _table(
                [["Name", "Netz", "VLAN", "Gateway"], *map(list, data.networks)],
                [width * 0.35, width * 0.25, width * 0.1, width * 0.3],
            ),
        ]
    if data.network_details and not compact:
        for name, rows in data.network_details:
            flow += [Paragraph(text(name), S["h3"]), _facts(rows, width), Spacer(1, 2 * mm)]
    if data.edges:
        flow += [
            Heading("Verbindungen", 1),
            _table(
                [["Verbindung", "Art", "Details"], *map(list, data.edges)],
                [width * 0.45, width * 0.15, width * 0.4],
            ),
        ]
    others = [r for r in data.records if not r.pinned]
    if others:
        flow.append(Heading("Dokumentation", 0))
        current_template = None
        for record in others:
            if record.template != current_template:
                current_template = record.template
                flow.append(Heading(current_template, 1))
            flow += _record(record, width)
    if data.general_access:
        flow += [
            Heading("Allgemeine Zugänge", 0),
            Paragraph(
                "Mit Passwörtern (Notfallhandbuch)."
                if data.emergency
                else "Passwörter sind nie im Bericht.",
                S["small"],
            ),
            Spacer(1, 2 * mm),
            _table(
                [["Zugang", "Details"], *map(list, data.general_access)], [width * 0.3, width * 0.7]
            ),
        ]
    if not compact and data.assets:
        flow += [PageBreak(), Heading("Asset-Steckbriefe", 0)]
        current = None
        for section in data.assets:
            if section.type_label != current:
                current = section.type_label
                flow.append(Heading(current, 1))
            flow += _asset(section, width, data.emergency)
            flow.append(Spacer(1, 7 * mm))
    doc.multiBuild(flow)
