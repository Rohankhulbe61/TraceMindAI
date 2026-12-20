"""Reusable ReportLab Design System for TraceMind AI Digital Forensic Intelligence Dossiers."""

import re
from typing import Any, Dict, List, Optional, Sequence, Tuple
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_LEFT, TA_RIGHT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.pdfgen import canvas
from reportlab.platypus import (
    BaseDocTemplate,
    Frame,
    KeepTogether,
    PageTemplate,
    Paragraph,
    Spacer,
    Table,
    TableStyle,
)

# ---------------------------------------------------------------------------
# Brand & Semantic Palette (Graphite / Charcoal + Champagne + Crisp Paper)
# ---------------------------------------------------------------------------

COVER_BG = colors.HexColor("#121215")
COVER_CARD_BG = colors.HexColor("#1B1C21")
COVER_BORDER = colors.HexColor("#35322D")
COVER_ACCENT_SOFT = colors.HexColor("#262420")
COVER_TEXT_PRIMARY = colors.HexColor("#F3F0EA")
COVER_TEXT_SECONDARY = colors.HexColor("#B4B8C0")
COVER_TEXT_MUTED = colors.HexColor("#89909C")

CHAMPAGNE = colors.HexColor("#D4A373")
CHAMPAGNE_DEEP = colors.HexColor("#9A6B3B")
CHAMPAGNE_RULE = colors.HexColor("#C79867")
CHAMPAGNE_TINT = colors.HexColor("#F9F4ED")

INK_DARK = colors.HexColor("#161920")
INK_BODY = colors.HexColor("#2A303B")
INK_MUTED = colors.HexColor("#5B6472")

PAPER_WHITE = colors.white
SURFACE_SUBTLE = colors.HexColor("#F7F8FA")
SURFACE_CARD = colors.HexColor("#FAFBFD")
HEADER_BG = colors.HexColor("#1E232B")
BORDER_LIGHT = colors.HexColor("#D5DCE4")
BORDER_SUBTLE = colors.HexColor("#E5E9F0")

SEMANTIC_STYLES: Dict[str, Dict[str, Any]] = {
    "critical": {
        "fg": colors.HexColor("#9B2626"),
        "fg_hex": "#9B2626",
        "bg": colors.HexColor("#FDF3F3"),
        "border": colors.HexColor("#E4B6B6"),
    },
    "high": {
        "fg": colors.HexColor("#9B2626"),
        "fg_hex": "#9B2626",
        "bg": colors.HexColor("#FDF3F3"),
        "border": colors.HexColor("#E4B6B6"),
    },
    "medium": {
        "fg": colors.HexColor("#8B5A12"),
        "fg_hex": "#8B5A12",
        "bg": colors.HexColor("#FCF7EC"),
        "border": colors.HexColor("#E6CF9F"),
    },
    "warning": {
        "fg": colors.HexColor("#8B5A12"),
        "fg_hex": "#8B5A12",
        "bg": colors.HexColor("#FCF7EC"),
        "border": colors.HexColor("#E6CF9F"),
    },
    "low": {
        "fg": colors.HexColor("#236B4B"),
        "fg_hex": "#236B4B",
        "bg": colors.HexColor("#F2F8F4"),
        "border": colors.HexColor("#B6DAC6"),
    },
    "verified": {
        "fg": colors.HexColor("#236B4B"),
        "fg_hex": "#236B4B",
        "bg": colors.HexColor("#F2F8F4"),
        "border": colors.HexColor("#B6DAC6"),
    },
    "info": {
        "fg": colors.HexColor("#374C69"),
        "fg_hex": "#374C69",
        "bg": colors.HexColor("#F2F5F9"),
        "border": colors.HexColor("#C7D2E0"),
    },
    "neutral": {
        "fg": colors.HexColor("#4B5563"),
        "fg_hex": "#4B5563",
        "bg": colors.HexColor("#F4F5F7"),
        "border": colors.HexColor("#D2D6DC"),
    },
}


def resolve_semantic_key(raw_status: str) -> str:
    val = (raw_status or "").strip().upper()
    if val in {"HIGH", "CRITICAL", "REJECTED", "DISCREPANCY_FLAGGED"}:
        return "critical"
    if val in {"MEDIUM", "WARNING", "MISSING_TIMESTAMP", "REVIEW_RECOMMENDED", "PARTIAL", "SIGNIFICANT_EVIDENCE_GAPS"}:
        return "warning"
    if val in {"LOW", "ACCEPTED", "CONFIRMED", "VERIFIED", "VALID", "READY_FOR_REVIEW", "RESOLVED"}:
        return "verified"
    if val in {"CORRELATED_FINDING", "EXPLICIT_TZ", "INCIDENT_EVIDENCE"}:
        return "info"
    return "neutral"


# ---------------------------------------------------------------------------
# Typography System (A4 Proportions)
# ---------------------------------------------------------------------------

def build_report_styles() -> Dict[str, ParagraphStyle]:
    base = getSampleStyleSheet()
    return {
        "cover_kicker": ParagraphStyle(
            "TMCoverKicker",
            parent=base["Normal"],
            fontName="Helvetica-Bold",
            fontSize=10,
            leading=14,
            alignment=TA_CENTER,
            textColor=CHAMPAGNE,
            spaceAfter=6,
        ),
        "cover_title": ParagraphStyle(
            "TMCoverTitle",
            parent=base["Heading1"],
            fontName="Helvetica-Bold",
            fontSize=24,
            leading=29,
            alignment=TA_CENTER,
            textColor=COVER_TEXT_PRIMARY,
            spaceAfter=8,
        ),
        "cover_subtitle": ParagraphStyle(
            "TMCoverSubtitle",
            parent=base["Normal"],
            fontName="Helvetica",
            fontSize=10.5,
            leading=15,
            alignment=TA_CENTER,
            textColor=COVER_TEXT_SECONDARY,
            spaceAfter=10,
        ),
        "cover_case_title": ParagraphStyle(
            "TMCoverCaseTitle",
            parent=base["Normal"],
            fontName="Helvetica-Bold",
            fontSize=13,
            leading=17.5,
            alignment=TA_CENTER,
            textColor=COVER_TEXT_PRIMARY,
            spaceAfter=6,
        ),
        "cover_meta_key": ParagraphStyle(
            "TMCoverMetaKey",
            parent=base["Normal"],
            fontName="Helvetica-Bold",
            fontSize=8.5,
            leading=11.5,
            textColor=CHAMPAGNE,
        ),
        "cover_meta_val": ParagraphStyle(
            "TMCoverMetaVal",
            parent=base["Normal"],
            fontName="Helvetica",
            fontSize=9.2,
            leading=12.5,
            textColor=COVER_TEXT_PRIMARY,
            splitLongWords=1,
        ),
        "cover_disclaimer": ParagraphStyle(
            "TMCoverDisclaimer",
            parent=base["Normal"],
            fontName="Helvetica",
            fontSize=8.4,
            leading=12,
            alignment=TA_CENTER,
            textColor=COVER_TEXT_MUTED,
        ),
        "section_h1": ParagraphStyle(
            "TMSectionH1",
            parent=base["Heading1"],
            fontName="Helvetica-Bold",
            fontSize=17.5,
            leading=22,
            textColor=INK_DARK,
            spaceBefore=6,
            spaceAfter=4,
            keepWithNext=True,
        ),
        "sub_h2": ParagraphStyle(
            "TMSubH2",
            parent=base["Heading2"],
            fontName="Helvetica-Bold",
            fontSize=13,
            leading=17,
            textColor=INK_DARK,
            spaceBefore=9,
            spaceAfter=4,
            keepWithNext=False,
        ),
        "card_title": ParagraphStyle(
            "TMCardTitle",
            parent=base["Normal"],
            fontName="Helvetica-Bold",
            fontSize=10,
            leading=13.5,
            textColor=INK_DARK,
            keepWithNext=True,
        ),
        "body": ParagraphStyle(
            "TMBody",
            parent=base["Normal"],
            fontName="Helvetica",
            fontSize=10.5,
            leading=14.5,
            textColor=INK_BODY,
            spaceAfter=4,
            splitLongWords=1,
        ),
        "body_compact": ParagraphStyle(
            "TMBodyCompact",
            parent=base["Normal"],
            fontName="Helvetica",
            fontSize=9.5,
            leading=13.2,
            textColor=INK_BODY,
            spaceAfter=2,
            splitLongWords=1,
        ),
        "meta": ParagraphStyle(
            "TMMeta",
            parent=base["Normal"],
            fontName="Helvetica",
            fontSize=8.8,
            leading=12,
            textColor=INK_MUTED,
            spaceAfter=2,
            splitLongWords=1,
        ),
        "table_hdr": ParagraphStyle(
            "TMTableHdr",
            parent=base["Normal"],
            fontName="Helvetica-Bold",
            fontSize=9,
            leading=11.5,
            textColor=PAPER_WHITE,
        ),
        "table_cell": ParagraphStyle(
            "TMTableCell",
            parent=base["Normal"],
            fontName="Helvetica",
            fontSize=8.8,
            leading=11.8,
            textColor=INK_BODY,
            splitLongWords=0,
        ),
        "table_key": ParagraphStyle(
            "TMTableKey",
            parent=base["Normal"],
            fontName="Helvetica-Bold",
            fontSize=8.8,
            leading=11.8,
            textColor=INK_DARK,
            splitLongWords=0,
        ),
        "mono_cell": ParagraphStyle(
            "TMMonoCell",
            parent=base["Normal"],
            fontName="Courier",
            fontSize=7.3,
            leading=10.0,
            textColor=INK_BODY,
            splitLongWords=1,
        ),
        "badge_right": ParagraphStyle(
            "TMBadgeRight",
            parent=base["Normal"],
            fontName="Helvetica-Bold",
            fontSize=8.2,
            leading=10.5,
            alignment=TA_RIGHT,
        ),
        "kpi_label": ParagraphStyle(
            "TMKpiLabel",
            parent=base["Normal"],
            fontName="Helvetica-Bold",
            fontSize=8.2,
            leading=10.5,
            alignment=TA_CENTER,
            textColor=INK_MUTED,
        ),
        "kpi_val": ParagraphStyle(
            "TMKpiVal",
            parent=base["Normal"],
            fontName="Helvetica-Bold",
            fontSize=15,
            leading=18,
            alignment=TA_CENTER,
            textColor=INK_DARK,
        ),
    }


# ---------------------------------------------------------------------------
# Safe Text Escaping & Markup Helpers (Zero HTML Leakage)
# ---------------------------------------------------------------------------

_TAG_REPLACEMENTS = {
    "\u2014": "-",
    "\u2013": "-",
    "\u2018": "'",
    "\u2019": "'",
    "\u201c": '"',
    "\u201d": '"',
    "\u2022": "*",
    "\u2192": "->",
    "\u2194": "<->",
    "\u20b9": "INR ",
    "\u00a0": " ",
}


def sanitize_pdf_text(text: Any) -> str:
    """Normalize text for Helvetica/Courier rendering without broken glyphs or raw HTML."""
    s = str(text or "")
    s = s.replace("\r\n", "\n").replace("\r", "\n")
    for ch, rep in _TAG_REPLACEMENTS.items():
        s = s.replace(ch, rep)
    # Remove any non-printable ASCII control bytes except newline/tab
    s = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", s)

    # Break ultra-long underscore-joined filenames (e.g. TM-2026-014_Synthetic_Evidence.zip,
    # employee_statement.txt) cleanly after '_' so narrow table cells never overflow horizontally.
    def _wrap_underscored(match: re.Match) -> str:
        tok = match.group(0)
        if len(tok) <= 18 or "_" not in tok or "." not in tok:
            return tok
        parts = tok.split("_")
        lines_out: List[str] = []
        cur = ""
        for idx, part in enumerate(parts):
            piece = part + ("_" if idx < len(parts) - 1 else "")
            if cur and len(cur) + len(piece) > 16:
                lines_out.append(cur)
                cur = piece
            else:
                cur += piece
        if cur:
            lines_out.append(cur)
        return "\n".join(lines_out)

    s = re.sub(r"[A-Za-z0-9][A-Za-z0-9._\-]{17,}", _wrap_underscored, s)
    return s


def safe_escape(text: Any) -> str:
    """XML-escape untrusted content cleanly before wrapping inside ReportLab markup."""
    return escape(sanitize_pdf_text(text), {"'": "&apos;", '"': "&quot;"})


def clip_clean(text: Any, max_len: int = 360) -> str:
    """Truncate long excerpts cleanly on word boundaries without mid-identifier slicing."""
    cleaned = re.sub(r"\s+", " ", sanitize_pdf_text(text)).strip()
    if len(cleaned) <= max_len:
        return cleaned
    cutoff = cleaned.rfind(" ", 0, max_len - 3)
    if cutoff < int(max_len * 0.55):
        cutoff = max_len - 3
    return cleaned[:cutoff].rstrip(" ,;:") + "..."


def wrap_hash_tokens(digest: str, chunk: int = 32) -> str:
    """Insert clean line break inside long hex hashes so columns never overflow."""
    clean = sanitize_pdf_text(digest).strip()
    if len(clean) <= chunk:
        return clean
    return "\n".join(clean[i : i + chunk] for i in range(0, len(clean), chunk))


def plain_para(text: Any, style: ParagraphStyle) -> Paragraph:
    """Render untrusted plain text safely into a ReportLab Paragraph preserving line breaks."""
    escaped = safe_escape(text).replace("\n", "<br/>")
    return Paragraph(escaped or "-", style)


def markup_para(markup: str, style: ParagraphStyle) -> Paragraph:
    """Create a Paragraph from pre-sanitized ReportLab XML markup."""
    return Paragraph(markup, style)


def labeled_line_para(items: Sequence[Tuple[str, Any]], style: ParagraphStyle, join_str: str = "<br/>") -> Paragraph:
    """Build a multi-line labeled paragraph with escaped values and bold labels."""
    parts: List[str] = []
    for label, val in items:
        lbl = safe_escape(label)
        v = safe_escape(val).replace("\n", "<br/>")
        parts.append(f"<b>{lbl}:</b> {v}")
    return Paragraph(join_str.join(parts), style)


def render_inline_bold_line(line: str) -> str:
    """Safely convert simple **bold** markdown segments in narrative notes into ReportLab <b> tags."""
    tokens = re.split(r"(\*\*[^*]+\*\*)", sanitize_pdf_text(line))
    out: List[str] = []
    for tok in tokens:
        if tok.startswith("**") and tok.endswith("**") and len(tok) > 4:
            out.append(f"<b>{safe_escape(tok[2:-2])}</b>")
        else:
            out.append(safe_escape(tok))
    return "".join(out)


def markdown_blocks_to_flowables(text: str, styles: Dict[str, ParagraphStyle], max_lines: int = 120) -> List[Any]:
    """Convert markdown notes/narratives safely into styled ReportLab paragraphs without literal ** tags."""
    flowables: List[Any] = []
    for raw_ln in sanitize_pdf_text(text).splitlines()[:max_lines]:
        ln = raw_ln.strip()
        if not ln:
            flowables.append(Spacer(1, 3))
            continue
        if ln.startswith("## "):
            flowables.append(Paragraph(f"<b>{safe_escape(ln[3:])}</b>", styles["sub_h2"]))
        elif ln.startswith("# "):
            flowables.append(Paragraph(f"<b>{safe_escape(ln[2:])}</b>", styles["card_title"]))
        elif ln.startswith(("- ", "* ")):
            flowables.append(Paragraph(f"* {render_inline_bold_line(ln[2:])}", styles["body_compact"]))
        else:
            flowables.append(Paragraph(render_inline_bold_line(ln), styles["body_compact"]))
    return flowables


# ---------------------------------------------------------------------------
# Reusable Structural Components
# ---------------------------------------------------------------------------

def section_heading(number_str: str, title: str, styles: Dict[str, ParagraphStyle], width_mm: float = 178.0) -> List[Any]:
    """Consistent section heading with warm Champagne accent bar kept attached to following block."""
    lbl = f"{number_str}. {title}" if number_str else title
    bar = Table(
        [[""]],
        colWidths=[width_mm * mm],
        rowHeights=[0.7 * mm],
    )
    bar.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, -1), CHAMPAGNE_RULE),
                ("LEFTPADDING", (0, 0), (-1, -1), 0),
                ("RIGHTPADDING", (0, 0), (-1, -1), 0),
                ("TOPPADDING", (0, 0), (-1, -1), 0),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
            ]
        )
    )
    bar.hAlign = "LEFT"
    return [KeepTogether([Spacer(1, 4 * mm), plain_para(lbl, styles["section_h1"]), bar, Spacer(1, 3 * mm)])]


def sub_heading(title: str, styles: Dict[str, ParagraphStyle]) -> Paragraph:
    return plain_para(title, styles["sub_h2"])


def styled_table(
    rows: List[List[Any]],
    col_widths_mm: Sequence[float],
    styles: Dict[str, ParagraphStyle],
    *,
    repeat_rows: int = 1,
    header_row: bool = True,
    zebra: bool = True,
) -> Table:
    """Create a legible A4 forensic table with repeated headers, padding, and subtle borders."""
    from copy import copy
    def wrap_cell(cell):
        if isinstance(cell, str):
            cell = plain_para(cell, styles["table_cell"])
        if isinstance(cell, Paragraph):
            cell.style = copy(cell.style)
            cell.style.wordWrap = "CJK"
            cell.style.splitLongWords = 1
        return cell

    tbl = Table(
        [[wrap_cell(cell) for cell in row] for row in rows],
        colWidths=[w * mm for w in col_widths_mm],
        repeatRows=repeat_rows if header_row and len(rows) > 1 else 0,
        splitByRow=1,
    )
    cmds: List[Any] = [
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (-1, -1), 6),
        ("RIGHTPADDING", (0, 0), (-1, -1), 6),
        ("TOPPADDING", (0, 0), (-1, -1), 5),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
        ("LINEBELOW", (0, 0), (-1, -1), 0.4, BORDER_LIGHT),
        ("BOX", (0, 0), (-1, -1), 0.6, BORDER_LIGHT),
        ("INNERGRID", (0, 0), (-1, -1), 0.35, BORDER_SUBTLE),
    ]
    if header_row:
        cmds.extend(
            [
                ("BACKGROUND", (0, 0), (-1, 0), HEADER_BG),
                ("TEXTCOLOR", (0, 0), (-1, 0), PAPER_WHITE),
                ("LINEBELOW", (0, 0), (-1, 0), 1.0, CHAMPAGNE_RULE),
            ]
        )
        if zebra and len(rows) > 2:
            for r_idx in range(2, len(rows), 2):
                cmds.append(("BACKGROUND", (0, r_idx), (-1, r_idx), SURFACE_SUBTLE))
    elif zebra and len(rows) > 1:
        for r_idx in range(1, len(rows), 2):
            cmds.append(("BACKGROUND", (0, r_idx), (-1, r_idx), SURFACE_SUBTLE))

    tbl.setStyle(TableStyle(cmds))
    tbl.hAlign = "LEFT"
    return tbl


def key_value_table(
    pairs: Sequence[Tuple[str, Any]],
    styles: Dict[str, ParagraphStyle],
    *,
    key_width_mm: float = 46.0,
    val_width_mm: float = 132.0,
    mono_keys: Optional[set[str]] = None,
) -> Table:
    rows = []
    mono_keys = mono_keys or set()
    for k, v in pairs:
        v_style = styles["mono_cell"] if k in mono_keys else styles["table_cell"]
        rows.append([plain_para(k, styles["table_key"]), plain_para(v, v_style)])
    tbl = Table(rows, colWidths=[key_width_mm * mm, val_width_mm * mm], splitByRow=1)
    tbl.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (0, -1), SURFACE_SUBTLE),
                ("BOX", (0, 0), (-1, -1), 0.6, BORDER_LIGHT),
                ("INNERGRID", (0, 0), (-1, -1), 0.35, BORDER_SUBTLE),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LEFTPADDING", (0, 0), (-1, -1), 7),
                ("RIGHTPADDING", (0, 0), (-1, -1), 7),
                ("TOPPADDING", (0, 0), (-1, -1), 5),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
            ]
        )
    )
    tbl.hAlign = "LEFT"
    return tbl


def callout_box(
    title: str,
    body_text: str,
    styles: Dict[str, ParagraphStyle],
    *,
    kind: str = "neutral",
    width_mm: float = 178.0,
) -> Table:
    pal = SEMANTIC_STYLES.get(kind, SEMANTIC_STYLES["neutral"])
    content = markup_para(
        f"<font color='{pal['fg_hex']}'><b>{safe_escape(title)}</b></font><br/>{safe_escape(body_text)}",
        styles["body_compact"],
    )
    tbl = Table([[content]], colWidths=[width_mm * mm])
    tbl.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, -1), pal["bg"]),
                ("BOX", (0, 0), (-1, -1), 0.5, pal["border"]),
                ("LINEBEFORE", (0, 0), (0, -1), 2.5, pal["fg"]),
                ("LEFTPADDING", (0, 0), (-1, -1), 9),
                ("RIGHTPADDING", (0, 0), (-1, -1), 9),
                ("TOPPADDING", (0, 0), (-1, -1), 7),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 7),
            ]
        )
    )
    tbl.hAlign = "LEFT"
    return tbl


def finding_card(
    title: str,
    badge_label: str,
    badge_status_key: str,
    detail_pairs: Sequence[Tuple[str, Any]],
    styles: Dict[str, ParagraphStyle],
    *,
    width_mm: float = 178.0,
) -> KeepTogether:
    pal = SEMANTIC_STYLES.get(badge_status_key, SEMANTIC_STYLES["neutral"])
    hdr_left = plain_para(title, styles["card_title"])
    hdr_right = markup_para(
        f"<font color='{pal['fg_hex']}'><b>{safe_escape(badge_label)}</b></font>",
        styles["badge_right"],
    )
    detail_p = labeled_line_para(detail_pairs, styles["body_compact"])
    tbl = Table(
        [
            [hdr_left, hdr_right],
            [detail_p, ""],
        ],
        colWidths=[(width_mm - 42.0) * mm, 42.0 * mm],
    )
    tbl.setStyle(
        TableStyle(
            [
                ("SPAN", (0, 1), (1, 1)),
                ("BACKGROUND", (0, 0), (1, 0), pal["bg"]),
                ("BACKGROUND", (0, 1), (1, 1), PAPER_WHITE),
                ("BOX", (0, 0), (-1, -1), 0.55, BORDER_LIGHT),
                ("LINEBEFORE", (0, 0), (0, -1), 2.2, pal["fg"]),
                ("LINEBELOW", (0, 0), (1, 0), 0.4, pal["border"]),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LEFTPADDING", (0, 0), (-1, -1), 8),
                ("RIGHTPADDING", (0, 0), (-1, -1), 8),
                ("TOPPADDING", (0, 0), (-1, -1), 5),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
            ]
        )
    )
    tbl.hAlign = "LEFT"
    return KeepTogether([tbl, Spacer(1, 3 * mm)])


# ---------------------------------------------------------------------------
# Document Template & NumberedCanvas (Cover vs Interior Pages)
# ---------------------------------------------------------------------------

def draw_cover_canvas(c: canvas.Canvas, doc: Any) -> None:
    """Render full-bleed dark graphite cover canvas, subtle forensic geometry, and TraceMind AI branding."""
    w, h = A4
    c.saveState()

    # Solid Graphite Near-Black Cover Background (No Gradients)
    c.setFillColor(COVER_BG)
    c.rect(0, 0, w, h, stroke=0, fill=1)

    # Subtle Outer Hairline Frame
    margin = 13 * mm
    c.setStrokeColor(COVER_BORDER)
    c.setLineWidth(0.75)
    c.rect(margin, margin, w - 2 * margin, h - 2 * margin, stroke=1, fill=0)

    # Restrained Forensic Graph Corner Motif (thin hairlines + subtle hollow nodes, zero clutter)
    c.setStrokeColor(colors.HexColor("#282520"))
    c.setLineWidth(0.6)
    cx_node, cy_node = w / 2.0, h - 42 * mm
    # Subtle concentric forensic lens arcs above wordmark
    c.circle(cx_node, cy_node + 12 * mm, 10 * mm, stroke=1, fill=0)
    c.setStrokeColor(CHAMPAGNE)
    c.setLineWidth(0.9)
    c.circle(cx_node, cy_node + 12 * mm, 5.2 * mm, stroke=1, fill=0)
    c.setFillColor(CHAMPAGNE)
    c.circle(cx_node, cy_node + 12 * mm, 1.4 * mm, stroke=0, fill=1)

    # Subtle horizontal connecting trace lines from emblem
    c.setStrokeColor(colors.HexColor("#2F2B25"))
    c.setLineWidth(0.6)
    c.line(cx_node - 42 * mm, cy_node + 12 * mm, cx_node - 13 * mm, cy_node + 12 * mm)
    c.line(cx_node + 13 * mm, cy_node + 12 * mm, cx_node + 42 * mm, cy_node + 12 * mm)
    c.setFillColor(colors.HexColor("#4A4034"))
    c.circle(cx_node - 42 * mm, cy_node + 12 * mm, 1.3 * mm, stroke=0, fill=1)
    c.circle(cx_node + 42 * mm, cy_node + 12 * mm, 1.3 * mm, stroke=0, fill=1)

    # Large Center-Aligned TraceMind AI Brand Wordmark (42 pt)
    brand_y = h - 71 * mm
    left_txt = "TraceMind "
    right_txt = "AI"
    w_left = c.stringWidth(left_txt, "Helvetica-Bold", 42) + 1.8 * len(left_txt)
    w_right = c.stringWidth(right_txt, "Helvetica-Bold", 42) + 1.8 * max(0, len(right_txt) - 1)
    total_w = w_left + w_right
    start_x = (w - total_w) / 2.0

    t_left = c.beginText(start_x, brand_y)
    t_left.setFont("Helvetica-Bold", 42)
    t_left.setCharSpace(1.8)
    t_left.setFillColor(COVER_TEXT_PRIMARY)
    t_left.textOut(left_txt)
    c.drawText(t_left)

    t_right = c.beginText(start_x + w_left, brand_y)
    t_right.setFont("Helvetica-Bold", 42)
    t_right.setCharSpace(1.8)
    t_right.setFillColor(CHAMPAGNE)
    t_right.textOut(right_txt)
    c.drawText(t_right)

    # Refined Champagne Rule below TraceMind AI brand
    c.setStrokeColor(CHAMPAGNE)
    c.setLineWidth(1.4)
    c.line(w / 2.0 - 32 * mm, brand_y - 9 * mm, w / 2.0 + 32 * mm, brand_y - 9 * mm)

    c.restoreState()


def draw_interior_canvas(c: canvas.Canvas, doc: Any) -> None:
    """Crisp interior header and footer rule (page number stamped later by NumberedCanvas)."""
    w, h = A4
    left_m = 16 * mm
    right_m = w - 16 * mm
    c.saveState()

    # Running Top Header
    c.setFont("Helvetica-Bold", 8)
    c.setFillColor(INK_DARK)
    c.drawString(left_m, h - 12 * mm, "TraceMind AI")
    c.setFont("Helvetica", 8)
    c.setFillColor(INK_MUTED)
    c.drawString(left_m + 22 * mm, h - 12 * mm, "|  Digital Forensic Intelligence Report")
    inv_label = f"Investigation: {getattr(doc, 'investigation_id', '')}"
    c.drawRightString(right_m, h - 12 * mm, inv_label)

    # Thin Champagne + Neutral Header Underline
    c.setStrokeColor(CHAMPAGNE_RULE)
    c.setLineWidth(0.75)
    c.line(left_m, h - 14.5 * mm, left_m + 24 * mm, h - 14.5 * mm)
    c.setStrokeColor(BORDER_LIGHT)
    c.setLineWidth(0.45)
    c.line(left_m + 24 * mm, h - 14.5 * mm, right_m, h - 14.5 * mm)

    # Bottom Footer Divider Rule
    c.setStrokeColor(BORDER_LIGHT)
    c.setLineWidth(0.45)
    c.line(left_m, 14.5 * mm, right_m, 14.5 * mm)

    c.restoreState()


class NumberedForensicCanvas(canvas.Canvas):
    """Two-pass ReportLab canvas stamping exact 'Page X of Y' on interior pages (skipping Page 1 Cover)."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._saved_page_states: List[dict] = []
        self._investigation_id = ""

    def showPage(self):
        self._saved_page_states.append(dict(self.__dict__))
        self._startPage()

    def save(self):
        num_pages = len(self._saved_page_states)
        for state in self._saved_page_states:
            self.__dict__.update(state)
            self._draw_footer(num_pages)
            super().showPage()
        super().save()

    def _draw_footer(self, total_pages: int) -> None:
        page_num = self._pageNumber
        if page_num == 1:
            return
        w, _ = A4
        left_m = 16 * mm
        right_m = w - 16 * mm
        inv_str = getattr(self, "_investigation_id", "") or ""
        self.saveState()
        self.setFont("Helvetica", 8)
        self.setFillColor(INK_MUTED)
        self.drawString(
            left_m,
            10.2 * mm,
            f"Investigation: {inv_str}  |  Investigative Assistance Prototype (Non-Evidentiary Summary)",
        )
        self.drawRightString(right_m, 10.2 * mm, f"Page {page_num} of {total_pages}")
        self.restoreState()


def make_numbered_canvas(investigation_id: str):
    """Return a NumberedForensicCanvas subclass bound to the active investigation ID."""

    class _BoundForensicCanvas(NumberedForensicCanvas):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self._investigation_id = investigation_id

    return _BoundForensicCanvas


class ForensicDossierDocTemplate(BaseDocTemplate):
    """Two-template A4 doc (Cover + Interior) supporting clean margins and running headers."""

    def __init__(self, filename: str, investigation_id: str, **kwargs):
        super().__init__(filename, pagesize=A4, **kwargs)
        self.investigation_id = investigation_id
        w, h = A4

        cover_frame = Frame(
            18 * mm,
            20 * mm,
            w - 36 * mm,
            h - 120 * mm,  # Leaves generous headroom below centered TraceMind AI wordmark & Champagne rule
            id="cover_frame",
            topPadding=0,
            bottomPadding=0,
            leftPadding=0,
            rightPadding=0,
        )
        interior_frame = Frame(
            16 * mm,
            18 * mm,
            w - 32 * mm,
            h - 36 * mm,
            id="interior_frame",
            topPadding=0,
            bottomPadding=0,
            leftPadding=0,
            rightPadding=0,
        )

        self.addPageTemplates(
            [
                PageTemplate(id="cover", frames=[cover_frame], onPage=draw_cover_canvas),
                PageTemplate(id="interior", frames=[interior_frame], onPage=draw_interior_canvas),
            ]
        )
