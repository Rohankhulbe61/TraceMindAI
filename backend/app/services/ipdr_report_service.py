"""Short, computed IPDR PDF. The source rows remain in the companion CSV."""

from datetime import datetime, timezone
from pathlib import Path
from xml.sax.saxutils import escape

from reportlab.graphics.charts.barcharts import HorizontalBarChart
from reportlab.graphics.shapes import Drawing
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.enums import TA_CENTER
from reportlab.lib.units import mm
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle, PageBreak, KeepTogether

from app.config import settings
from app.utils.security import resolve_safe_path


def _mb(value):
    return f"{value / 1048576:,.1f} MB"


def build_ipdr_pdf(investigation, analysis: dict) -> Path:
    settings.reports_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S_%f")
    out = resolve_safe_path(settings.reports_dir, f"TraceMind_IPDR_{investigation.id}_{stamp}.pdf")
    styles = getSampleStyleSheet()
    styles.add(ParagraphStyle(name="IPDRTitle", parent=styles["Title"], textColor=colors.HexColor("#1E232B"), fontSize=18, leading=22))
    styles.add(ParagraphStyle(name="IPDRBody", parent=styles["BodyText"], fontSize=9, leading=13, spaceAfter=5))
    styles.add(ParagraphStyle(name="IPDRSmall", parent=styles["BodyText"], fontSize=8, leading=11, spaceAfter=3))
    styles.add(ParagraphStyle(name="IPDRSection", parent=styles["Heading1"], fontSize=13, leading=17, textColor=colors.HexColor("#263d56"), spaceBefore=6, spaceAfter=10))
    styles.add(ParagraphStyle(name="IPDRHead", parent=styles["Heading2"], fontSize=10, leading=13, spaceAfter=5))
    story = []

    def p(text, style="IPDRBody"):
        return Paragraph(escape(str(text)), styles[style])

    def section(title):
        story.append(p(title, "IPDRSection"))

    def table(rows, widths=None):
        data = [[p(cell, "IPDRSmall") for cell in row] for row in rows]
        t = Table(data, colWidths=widths, repeatRows=1, hAlign="LEFT")
        t.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#e8edf2")),
                               ("GRID", (0, 0), (-1, -1), 0.3, colors.HexColor("#cbd5df")),
                               ("VALIGN", (0, 0), (-1, -1), "TOP"),
                               ("LEFTPADDING", (0, 0), (-1, -1), 5),
                               ("RIGHTPADDING", (0, 0), (-1, -1), 5)]))
        story.append(t)
        story.append(Spacer(1, 4 * mm))

    def chart(title, rows, *, max_rows=12):
        story.append(p(title, "IPDRHead"))
        rows = sorted(rows, key=lambda r: r["sessions"], reverse=True)[:max_rows]
        if not rows:
            story.append(p("No accepted sessions."))
            return
        height = max(75, 17 * len(rows))
        drawing = Drawing(470, height + 20)
        graph = HorizontalBarChart()
        graph.x, graph.y = 145, 12
        graph.width, graph.height = 285, height - 5
        graph.data = [[r["sessions"] for r in reversed(rows)]]
        graph.categoryAxis.categoryNames = [str(r["value"])[:22] for r in reversed(rows)]
        graph.categoryAxis.labels.fontSize = 7
        graph.valueAxis.labels.fontSize = 7
        graph.bars[0].fillColor = colors.HexColor("#35577a")
        drawing.add(graph)
        story.append(drawing)

    totals, quality = analysis["totals"], analysis["quality"]
    story.append(p("IPDR traffic analysis", "IPDRTitle"))
    story.append(p(f"{investigation.title} | Generated {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}"))
    section("Summary")
    story.append(p(f"{totals['sessions']:,} accepted, nonduplicate sessions across {totals['subscribers']:,} numbers; "
                   f"{_mb(totals['uplink_bytes'])} uploaded and {_mb(totals['downlink_bytes'])} downloaded."))
    if analysis["leads"]:
        story.append(p(f"{len(analysis['leads'])} review leads met the configured rules. The highest ranked lead is "
                       f"{analysis['leads'][0]['title']} (source rows {', '.join(map(str, analysis['leads'][0]['source_rows'][:6]))})."))
    else:
        story.append(p("Nothing stands out under the configured thresholds."))
    story.append(p("These are review prompts from synthetic-style connection metadata. They do not establish a person, content, intent, or wrongdoing."))
    story.append(PageBreak())

    section("Data quality")
    table([["Measure", "Value"], ["Rows read", f"{quality.get('rows_read', 0):,}"],
           ["Accepted rows", f"{quality.get('rows_accepted', 0):,}"],
           ["Rejected rows", f"{quality.get('rows_rejected', 0):,}"],
           ["Duplicate sessions excluded", f"{quality.get('duplicates', 0):,}"],
           ["Sessions analyzed", f"{quality.get('sessions_analyzed', 0):,}"],
           ["Public tuple coverage", f"{100 * quality.get('public_tuple_coverage', 0):.1f}% of analyzed sessions"],
           ["Destination coverage", f"{100 * quality.get('destination_coverage', 0):.1f}% of analyzed sessions"],
           ["Handset / cell coverage", f"{100 * quality.get('handset_coverage', 0):.1f}% / {100 * quality.get('cell_coverage', 0):.1f}%"],
           ["Date range (IST)", f"{quality.get('date_start_ist') or '—'} to {quality.get('date_end_ist') or '—'}"]],
          [70 * mm, 100 * mm])
    for reason, count in quality.get("rejection_reasons", {}).items():
        story.append(p(f"Rejected: {count} row(s) — {reason}."))
    story.append(p("Completeness components: accepted rows / rows read; duplicate exclusions; valid subscriber and timestamp coverage among analyzed sessions. No investigative readiness score is assigned."))
    story.append(PageBreak())

    section("Traffic overview")
    story.append(p("Charts count sessions. Byte totals are shown with the daily and application tables below."))
    chart("Sessions by day (IST)", analysis["overview"]["day"], max_rows=14)
    chart("Sessions by hour (IST)", analysis["overview"]["hour"], max_rows=24)
    story.append(PageBreak())
    section("Applications and radio access")
    chart("Sessions by application", analysis["overview"]["application"], max_rows=10)
    chart("Sessions by RAT", analysis["overview"]["rat"], max_rows=8)
    for key, title in (("day", "Daily traffic"), ("application", "Application traffic")):
        story.append(p(title, "IPDRHead"))
        rows = sorted(analysis["overview"][key], key=lambda x: x["uplink_bytes"] + x["downlink_bytes"], reverse=True)[:10]
        table([["Group", "Sessions", "Upload", "Download"]] +
              [[r["value"], str(r["sessions"]), _mb(r["uplink_bytes"]), _mb(r["downlink_bytes"])] for r in rows],
              [62 * mm, 25 * mm, 40 * mm, 43 * mm])
    story.append(PageBreak())

    section("Priority leads")
    if not analysis["leads"]:
        story.append(p("Nothing stands out under the configured thresholds."))
    for lead in analysis["leads"][:12]:
        blocks = [p(f"#{lead['rank']}  {lead['title']}  | priority {lead['score']}", "IPDRHead"),
                  p(lead["what_happened"]), p("Compared with: " + lead["compared_with"]),
                  p("Why review: " + lead["why_it_matters"]),
                  p("Ranking: " + lead["ranking_reason"]),
                  p("Possible innocent explanation: " + lead["innocent_explanation"]),
                  p("IPDR limit: " + lead["ipdr_limit"]),
                  p("Next record: " + lead["next_record"]),
                  p("Source rows: " + ", ".join(map(str, lead["source_rows"])) +
                    (f" ({lead['source_row_count']} total)" if lead["source_row_count"] > len(lead["source_rows"]) else ""))]
        story.append(KeepTogether(blocks))
    if len(analysis["leads"]) > 12:
        story.append(p(f"Showing 12 of {len(analysis['leads'])} ranked leads. The full lead list is available in the analysis interface."))
    story.append(PageBreak())

    section("Profiles for flagged numbers")
    flagged = {n.strip() for lead in analysis["leads"] for n in lead["msisdn"].split(",")}
    for number in sorted(flagged)[:12]:
        profile = analysis["profiles"].get(number)
        if not profile:
            continue
        story.append(KeepTogether([p(number, "IPDRHead"),
            p(f"{profile['sessions']} sessions; {_mb(profile['uplink_bytes'])} uploaded, {_mb(profile['downlink_bytes'])} downloaded. "
              f"Usual session: {profile['median_session_duration_sec']:g} seconds, {_mb(profile['median_session_upload_bytes'])} uploaded, "
              f"{_mb(profile['median_session_downlink_bytes'])} downloaded; median daily upload {_mb(profile['median_daily_upload_bytes'])}."),
            p("Active hours (IST): " + ", ".join(f"{hour:02d}" for hour in profile["active_hours"])),
            p(f"{profile['distinct_destinations']} destinations, {profile['distinct_cells']} cells, {profile['distinct_handsets']} handsets. " +
              "Common destinations: " + ", ".join(x["value"] for x in profile["destinations"][:5])),
            p("Cells: " + ", ".join(x["value"] for x in profile["cells"][:5]) + "; handsets: " +
              ", ".join(x["value"] for x in profile["handsets"][:5]))]))
    if len(flagged) > 12:
        story.append(p(f"Showing 12 of {len(flagged)} flagged numbers. Search any number in the IPDR interface."))
    story.append(PageBreak())

    section("Attribution lookups")
    story.append(p("A public IP is shared by many subscribers. A lookup requires public IP, public source port, protocol, and a time that falls within a recorded session. The interface returns every matching number and marks more than one as ambiguous. No match remains unattributed; IP alone is never used."))
    summary = analysis.get("attribution_summary", {})
    story.append(p(f"{summary.get('ambiguous_interval_events', 0)} overlapping session starts have more than one number on the same public IP, port, and protocol."))
    examples = summary.get("examples", [])
    if examples:
        table([["Public tuple", "Time (IST)", "Matching numbers", "Source rows"]] +
              [[f"{x['public_ip']}:{x['public_port']}/{x['protocol']}", x["at_ist"],
                ", ".join(x["subscribers"]), ", ".join(map(str, x["source_rows"]))] for x in examples],
              [48 * mm, 45 * mm, 49 * mm, 28 * mm])
    story.append(p("Use the IPDR lookup in Evidence Intelligence to inspect exact source rows. Request carrier NAT allocation logs when a specific lead's tuple is ambiguous."))
    story.append(PageBreak())
    section("Gaps and next requests")
    if analysis.get("gaps"):
        story.append(p("Lead-specific gaps", "IPDRHead"))
        for gap in analysis["gaps"][:12]:
            story.append(p(f"Lead {gap['lead_id']}: {gap['reason']} {gap['request']}"))
    else:
        story.append(p("No lead-specific gap is raised."))
    story.append(p("Next records to request", "IPDRHead"))
    if analysis["leads"]:
        for lead in analysis["leads"][:12]:
            story.append(p(f"Lead #{lead['rank']}: {lead['next_record']}"))
    else:
        story.append(p("No lead-based request is suggested."))
    story.append(PageBreak())
    section("Method and limits")
    story.append(p(analysis["method"]))
    story.append(p("Thresholds: session upload at least " + _mb(settings.ipdr_min_session_upload_bytes) +
                   f" and {settings.ipdr_upload_ratio:g} times the number's median; daily upload at least " +
                   _mb(settings.ipdr_min_daily_upload_bytes) + f" and {settings.ipdr_upload_ratio:g} times its median day. "
                   "Rare destinations, regular intervals, and unusual night timing are prompts for corroboration."))
    story.append(p("IPDR does not contain email headers, message contents, identity verification, or cell coordinates. No cell distance conclusion is made without cell locations. The source CSV can be downloaded separately."))
    doc = SimpleDocTemplate(str(out), pagesize=A4, leftMargin=20 * mm, rightMargin=20 * mm,
                            topMargin=18 * mm, bottomMargin=18 * mm, title="TraceMind IPDR analysis")
    doc.build(story)
    return out
