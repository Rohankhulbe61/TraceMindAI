"""Structured-log findings-first executive PDF report builder & companion CSV exporter (WI-13)."""

import csv
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from reportlab.lib.units import mm
from reportlab.platypus import NextPageTemplate, PageBreak, Paragraph, Spacer, Table, TableStyle

from app.models.entities import EvidenceFile, Investigation, ReadinessAssessment, UserProfile
from app.services.report_design import (
    COVER_BORDER,
    COVER_CARD_BG,
    ForensicDossierDocTemplate,
    build_report_styles,
    callout_box,
    clip_clean,
    finding_card,
    key_value_table,
    make_numbered_canvas,
    plain_para,
    resolve_semantic_key,
    section_heading,
    styled_table,
    sub_heading,
    wrap_hash_tokens,
)


def _fmt_utc(dt: Optional[datetime], fallback: str = "N/A") -> str:
    if dt is None:
        return fallback
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    else:
        dt = dt.astimezone(timezone.utc)
    return dt.strftime("%Y-%m-%d %H:%M:%S UTC")


def _fmt_iso_short(iso: Optional[str]) -> str:
    if not iso:
        return "-"
    return iso.replace("T", " ").replace("+00:00", "Z")[:19]


def export_series_csv(out_csv_path: Path, series_aggregations: List[Dict[str, Any]]) -> Path:
    """Export companion CSV containing every collapsed series' member event IDs (WI-13 / AT-13)."""
    out_csv_path.parent.mkdir(parents=True, exist_ok=True)
    with out_csv_path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow([
            "series_id", "label", "rule", "stage", "event_count",
            "first_event_id", "last_event_id", "time_start", "time_end", "event_id",
        ])
        for ser in series_aggregations:
            for eid in ser.get("member_event_ids") or []:
                writer.writerow([
                    ser.get("series_id", ""),
                    ser.get("label", ""),
                    ser.get("rule", ""),
                    ser.get("stage", ""),
                    ser.get("event_count", 0),
                    ser.get("first_event_id", ""),
                    ser.get("last_event_id", ""),
                    ser.get("time_start", ""),
                    ser.get("time_end", ""),
                    eid,
                ])
    return out_csv_path


def build_structured_investigation_pdf(
    *,
    out_path: Path,
    csv_path: Path,
    investigation: Investigation,
    owner: Optional[UserProfile],
    evidence_files: List[EvidenceFile],
    sa: Dict[str, Any],
    readiness: Optional[ReadinessAssessment],
    generated_at: datetime,
    reviews=(), audit_logs=(),
) -> Path:
    """Build crisp findings-first executive dossier (<=80 pages) for structured-log investigations.

    Section order per WI-13:
      1. Cover + Executive Summary (verdict-style non-accusatory, impact, IOCs, top-5 actions)
      2. Key Findings (ranked by confidence x impact, ATT&CK, event IDs, counter-explanations)
      3. Reconstructed Incident Timeline (corrected UTC vs raw, phases, <=100 rows)
      4. Explained-by-Context Table (decoys with matching ticket/baseline attributes)
      5. Evidence Quality & Clock Findings (WI-02 / WI-04)
      6. Evidence Gaps (WI-11) & Entity Resolution + Per-IP Verdict Table (WI-12)
      7. Level 2 Cross-Source Correlations & Level 3 Hypotheses (WI-09 / WI-10)
      8. Readiness Score & Factor Breakdown (WI-14)
      9. Appendix: Deduplicated Event Listing (series collapsed with link to companion CSV)
    """
    export_series_csv(csv_path, sa.get("series_aggregations", []))

    styles = build_report_styles()
    doc = ForensicDossierDocTemplate(
        str(out_path),
        investigation_id=investigation.id,
        title=f"TraceMind AI Report - {investigation.id}",
    )
    story: List[Any] = []

    findings = sa.get("findings", [])
    mal_findings = [f for f in findings if f.get("label") == "malicious"]
    exp_findings = [f for f in findings if f.get("label") == "explained"]
    ctx_findings = [f for f in findings if f.get("label") == "context"]
    correlations = sa.get("correlations", [])
    hypotheses = sa.get("hypotheses", [])
    primary_hyp = hypotheses[0] if hypotheses else {}
    gaps = sa.get("gaps", [])
    er_cands = sa.get("entity_candidates", [])
    ip_verdicts = sa.get("ip_verdicts", [])
    q_findings = sa.get("quality_findings", [])
    clock = sa.get("clock_analysis", {})
    skew_findings = clock.get("skew_findings", [])
    late_findings = clock.get("late_ingest_findings", [])
    ord_anoms = clock.get("ordering_anomalies", [])
    metrics = sa.get("summary_metrics", {})
    fraud = metrics.get("fraud") or {}
    exfil_bytes = int(metrics.get("exfil_bytes") or 0)
    exfil_chunks = int(metrics.get("exfil_chunks") or 0)
    series_aggs = sa.get("series_aggregations", [])

    inv_owner = owner.display_name if owner and owner.display_name else investigation.owner_uid
    inv_role = owner.role if owner else "Cybercrime Investigator"
    span_str = (
        f"{_fmt_iso_short(primary_hyp.get('time_start'))} to {_fmt_iso_short(primary_hyp.get('time_end'))} UTC"
        if primary_hyp.get("time_start")
        else ""
    )

    # =========================================================================
    # PAGE 1 — COVER PAGE
    # =========================================================================
    story.append(plain_para("DIGITAL FORENSIC INTELLIGENCE REPORT", styles["cover_kicker"]))
    story.append(
        plain_para(
            "Findings-First Structured Log Intelligence Dossier — Explainable, Non-Evidentiary Investigative Assistance.",
            styles["cover_subtitle"],
        )
    )
    story.append(Spacer(1, 7 * mm))
    story.append(plain_para(investigation.title, styles["cover_case_title"]))
    story.append(Spacer(1, 8 * mm))

    from collections import Counter
    reviews = [f for f in reviews if f.review_status != "PENDING" or
               (f.score_breakdown_json or {}).get("label") != "explained"]
    decisions = {finding.id: finding.review_status for finding in reviews}
    totals = Counter(decisions.values())
    review_summary = " | ".join(f"{status} {totals[status]}" for status in
                                ("PENDING", "ACCEPTED", "REJECTED", "INCONCLUSIVE"))
    draft = (
        f"DRAFT - {totals['PENDING']} findings pending review" if totals["PENDING"]
        else "Review complete" if decisions else "No findings to review"
    )
    coverage = sa.get("schema_coverage")
    incomplete = coverage is not None and min(coverage["event_share"], coverage["pair_share"]) < .60
    if incomplete:
        unknown = coverage["unrecognized"]
        story.append(plain_para(
            f"ANALYSIS INCOMPLETE — {len(unknown)} of {coverage['pair_count']} source/type combinations are not recognised",
            styles["body"],
        ))
        story.append(plain_para(
            ", ".join(f"{row['source']}/{row['type']} ({row['event_count']})" for row in unknown),
            styles["body_compact"],
        ))
    score_text = "N/A" if incomplete else "Not computed"
    if readiness and not incomplete:
        score_text = f"{readiness.readiness_score:.1f}/100 - "
        if readiness.capped_by:
            raw = readiness.uncapped_level.replace("_", " ").capitalize()
            score_text += f"capped to '{readiness.readiness_label}' by {readiness.capped_by} (uncapped: {raw})"
        else:
            score_text += readiness.readiness_label
    cover_rows = [
        ("REVIEW STATUS", draft),
        ("INVESTIGATION ID", investigation.id),
        ("DATASET / CASE REF", sa.get("dataset_id") or investigation.id),
        *([("INCIDENT SPAN (CORRECTED UTC)", span_str)] if span_str else []),
        ("RECORDS PARSED", f"{sa.get('total_event_lines', 0)} lines ({sa.get('distinct_event_count', 0)} distinct, {sa.get('duplicate_count', 0)} exact duplicates)"),
        ("INVESTIGATOR", f"{inv_owner} | {inv_role}"),
        ("GENERATED (UTC)", _fmt_utc(generated_at)),
    ]
    tbl_cover = Table(
        [[plain_para(k, styles["cover_meta_key"]), plain_para(v, styles["cover_meta_val"])] for k, v in cover_rows],
        colWidths=[54 * mm, 120 * mm],
    )
    tbl_cover.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, -1), COVER_CARD_BG),
                ("BOX", (0, 0), (-1, -1), 0.8, COVER_BORDER),
                ("INNERGRID", (0, 0), (-1, -1), 0.4, COVER_BORDER),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LEFTPADDING", (0, 0), (-1, -1), 9),
                ("RIGHTPADDING", (0, 0), (-1, -1), 9),
                ("TOPPADDING", (0, 0), (-1, -1), 7),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 7),
            ]
        )
    )
    tbl_cover.hAlign = "CENTER"
    story.append(tbl_cover)
    story.append(Spacer(1, 14 * mm))
    story.append(
        plain_para(
            "NON-EVIDENTIARY DISCLAIMER: TraceMind AI provides deterministic investigative-assistance leads "
            "requiring human verification (PENDING/ACCEPTED/REJECTED). It does not assign legal guilt, intent, or factual certainty.",
            styles["cover_disclaimer"],
        )
    )
    story.append(NextPageTemplate("interior"))
    story.append(PageBreak())
    story.append(sub_heading("Contents", styles))
    routine_alerts = sa.get("routine_alerts", [])
    optional_sections = {3: bool(mal_findings or ctx_findings), 4: bool(exp_findings),
                         7: bool(correlations or hypotheses), 10: bool(series_aggs or routine_alerts)}
    for number, title in enumerate(STRUCTURED_OUTLINE, 1):
        if not optional_sections.get(number, True):
            continue
        story.append(plain_para(f"{number}. {title}", styles["body_compact"]))
    story.append(Spacer(1, 5 * mm))

    # =========================================================================
    # SECTION 1 — EXECUTIVE SUMMARY
    # =========================================================================
    story.extend(section_heading("1", STRUCTURED_OUTLINE[0], styles))
    ent_sum = primary_hyp.get("entities") or {}
    story.append(
        plain_para(
            (f"The primary hypothesis spans {span_str} and covers {primary_hyp['stage_count']} stages. "
             if primary_hyp.get("stage_count") else "") +
            f"The analysis identified {len(mal_findings)} potential threats, {len(ctx_findings)} contextual findings "
            f"and {len(correlations)} cross-source correlations. "
            "Review the cited records and alternative explanations before attributing activity to an individual.",
            styles["body"],
        )
    )
    story.append(Spacer(1, 3 * mm))

    exec_tbl = [
        [plain_para("Dimension", styles["table_hdr"]), plain_para("Summary", styles["table_hdr"])],
        [plain_para("Human review status", styles["table_key"]), plain_para(draft + " | " + review_summary, styles["table_cell"])],
        *[
            [plain_para(label, styles["table_key"]), plain_para(", ".join(ent_sum[key]), styles["table_cell"])]
            for key, label in (
                ("compromised_accounts", "Potentially compromised accounts"),
                ("targeted_accounts", "Targeted accounts"),
                ("hosts", "Affected Hosts"), ("iocs_ips", "Key IOC IPs"), ("iocs_domains", "Key IOC Domains"),
            ) if ent_sum.get(key)
        ],
        [plain_para("Quality / Clock / Gaps", styles["table_key"]), plain_para(f"{len(q_findings)} data-quality defect(s) | {len(skew_findings)} clock finding(s) | {len(late_findings)} late-ingest batch(es) | {len(gaps)} actionable gap(s)", styles["table_cell"])],
        [plain_para("Readiness Score", styles["table_key"]), plain_para(score_text, styles["table_cell"])],
    ]
    if exfil_bytes:
        exec_tbl.append([plain_para("Data transferred", styles["table_key"]),
                         plain_para(f"{exfil_bytes:,} bytes ({exfil_chunks} chunks)", styles["table_cell"])])
    if fraud.get("amount"):
        payment = [" ".join(str(fraud[key]) for key in ("currency", "amount") if fraud.get(key))]
        for key, label in (
            ("vendor", "Vendor"), ("invoice", "Invoice"),
            ("old_acct_last4", "Previous account ending"), ("new_acct_last4", "New account ending"),
        ):
            if fraud.get(key):
                payment.append(f"{label} {fraud[key]}")
        if fraud.get("released_by"):
            payment.append("Released by " + ", ".join(fraud["released_by"]))
        exec_tbl.append([
            plain_para("Payment under review", styles["table_key"]),
            plain_para(" | ".join(payment), styles["table_cell"]),
        ])
    story.append(styled_table(exec_tbl, [42.0, 136.0], styles))
    story.append(Spacer(1, 3 * mm))

    actions = primary_hyp.get("recommended_actions") or []
    if actions:
        story.append(sub_heading(f"Top {min(5, len(actions))} Recommended Verification Actions", styles))
    for idx, act in enumerate(actions[:5], start=1):
        story.append(plain_para(f"{idx}. {act}", styles["body_compact"]))
    story.append(Spacer(1, 2 * mm))

    # =========================================================================
    # SECTION 2 — KEY FINDINGS (BEFORE ANY EVENT LISTING!)
    # =========================================================================
    story.extend(section_heading("2", STRUCTURED_OUTLINE[1], styles))
    story.append(
        plain_para(
            "Findings are ranked chronologically within severity tier (HIGH first). Each finding cites rule ID, "
            "MITRE ATT&CK technique, source event IDs, thresholds hit, and benign alternatives. All items start PENDING.",
            styles["body_compact"],
        )
    )
    conf_rank = {"HIGH": 0, "MEDIUM": 1, "LOW": 2}
    ranked_mal = sorted(
        mal_findings,
        key=lambda f: (conf_rank.get(f.get("severity", "LOW"), 3), f.get("time_start") or ""),
    )
    for f in ranked_mal:
        eids = f.get("event_ids") or []
        eid_disp = ", ".join(eids[:10]) + (f" ... (+{len(eids)-10} more; see Appendix CSV)" if len(eids) > 10 else "")
        rule_details = [f["rule"], f.get("tactic") or f["stage_hint"]]
        if f["mitre_attack"]:
            rule_details.append(f["mitre_attack"])
        pairs = [
            ("Rule / Stage / ATT&CK", " | ".join(rule_details + [f"Events: {f['event_count']}"])),
            ("Time Span (Corrected UTC)", f"{_fmt_iso_short(f.get('time_start'))} to {_fmt_iso_short(f.get('time_end'))}"),
            ("Cited Event IDs", eid_disp),
            ("Rationale", f["rationale"]),
            ("Thresholds Hit", "; ".join(f.get("thresholds_hit") or [])),
            ("Alternative / Counter Context", f.get("benign_alternatives") or ""),
            ("Review Status", decisions.get(f["id"], "PENDING")),
        ]
        if related := f.get("related_event_ids"):
            sample = ", ".join(related[:5])
            pairs.append(("Related Event IDs", sample + (f" (+{len(related) - 5} more)" if len(related) > 5 else "")))
        story.append(finding_card(f"[{f['id']}] {f['title']}", f"{f['confidence']} | {f['severity']}", resolve_semantic_key(f["severity"]), pairs, styles))

    if ctx_findings:
        story.append(sub_heading(f"2.1 Defender-Process & Response Context Findings ({len(ctx_findings)})", styles))
        for f in ctx_findings:
            pairs = [
                ("Rule / Stage", f"{f['rule']} | {f['stage_hint']} | Events: {f['event_count']}"),
                ("Cited Event IDs", ", ".join((f.get("event_ids") or [])[:10])),
                ("Rationale", f["rationale"]),
                ("Review Status", decisions.get(f["id"], "PENDING")),
            ]
            story.append(finding_card(f"[{f['id']}] {f['title']}", f["severity"], resolve_semantic_key(f["severity"]), pairs, styles))

    # =========================================================================
    # SECTION 3 — RECONSTRUCTED INCIDENT TIMELINE (<=100 ROWS, RAW VS CORRECTED)
    # =========================================================================
    if optional_sections[3]:
        story.extend(section_heading("3", STRUCTURED_OUTLINE[2], styles))
        key_timeline_rows = []
        for f in ranked_mal + ctx_findings:
            refs = sorted(f.get("event_refs") or [], key=lambda r: r.get("ts_corrected_utc") or "")
            # Take concise representative events for bulk series (first & last) to stay <=100 rows
            pick = [refs[0], refs[-1]] if len(refs) > 4 else refs
            for r in pick:
                key_timeline_rows.append(
                    (
                        r.get("ts_corrected_utc") or "",
                        r.get("ts_raw") or "",
                        f["stage_hint"],
                        r.get("source") or "",
                        f"{r.get('event_id')} ({r.get('type')})",
                        clip_clean(f["title"] if len(refs) <= 4 else f"[{len(refs)}x series] {f['title']}", 110),
                    )
                )
        key_timeline_rows.sort(key=lambda x: x[0])
        key_timeline_rows = key_timeline_rows[:95]

        tl_rows = [
            [
                plain_para("Corrected UTC", styles["table_hdr"]),
                plain_para("Recorded Raw", styles["table_hdr"]),
                plain_para("Phase / Stage", styles["table_hdr"]),
                plain_para("Source", styles["table_hdr"]),
                plain_para("Event ID & Type", styles["table_hdr"]),
                plain_para("Summary", styles["table_hdr"]),
            ]
        ]
        for corr_iso, raw_ts, stg, src, eid_t, summ in key_timeline_rows:
            tl_rows.append(
                [
                    plain_para(_fmt_iso_short(corr_iso), styles["mono_cell"]),
                    plain_para(clip_clean(raw_ts, 26), styles["mono_cell"]),
                    plain_para(stg, styles["table_cell"]),
                    plain_para(src, styles["table_cell"]),
                    plain_para(eid_t, styles["mono_cell"]),
                    plain_para(summ, styles["table_cell"]),
                ]
            )
        story.append(styled_table(tl_rows, [25, 27, 32, 23, 32, 39], styles))

    # =========================================================================
    # SECTION 4 — EXPLAINED-BY-CONTEXT TABLE (DECOYS)
    # =========================================================================
    if optional_sections[4]:
        story.extend(section_heading("4", STRUCTURED_OUTLINE[3], styles))
        story.append(
            plain_para(
                "Benign look-alike activity is separated from malicious findings. Events matched approved change tickets "
                "only when >=3 attributes aligned (time-only matches never explain activity). Investigators may reject any explanation.",
                styles["body_compact"],
            )
        )
        exp_rows = [
            [
                plain_para("Stage / Category", styles["table_hdr"]),
                plain_para("Count", styles["table_hdr"]),
                plain_para("Explained By", styles["table_hdr"]),
                plain_para("Matching Attributes", styles["table_hdr"]),
                plain_para("Rationale", styles["table_hdr"]),
            ]
        ]
        for f in exp_findings:
            tickets = [ref["event_id"] for ref in f["event_refs"] if ref["source"] == "ITSM"]
            exp_rows.append(
                [
                    plain_para(f["stage_hint"], styles["table_key"]),
                    plain_para(str(f["event_count"]), styles["table_cell"]),
                    plain_para(" ".join([f.get("explained_by") or "Baseline", *tickets]), styles["table_cell"]),
                    plain_para(", ".join(f.get("matched_attributes") or []), styles["table_cell"]),
                    plain_para(clip_clean(f["rationale"], 180), styles["table_cell"]),
                ]
            )
        story.append(styled_table(exp_rows, [29.0, 14.0, 39.0, 36.0, 60.0], styles))

    # =========================================================================
    # SECTION 5 — EVIDENCE QUALITY & CLOCK FINDINGS
    # =========================================================================
    story.extend(section_heading("5", STRUCTURED_OUTLINE[4], styles))
    story.append(sub_heading(f"5.1 Data-Quality Defects ({len(q_findings)} items)", styles))
    q_rows = [
        [
            plain_para("Event ID", styles["table_hdr"]),
            plain_para("Defect Kind", styles["table_hdr"]),
            plain_para("Line", styles["table_hdr"]),
            plain_para("Severity", styles["table_hdr"]),
            plain_para("Details", styles["table_hdr"]),
        ]
    ]
    counts = Counter(q["kind"] for q in q_findings)
    shown = Counter()
    for q in q_findings:
        kind = q["kind"]
        if shown[kind] >= 20:
            continue
        shown[kind] += 1
        q_rows.append(
            [
                plain_para(q.get("event_id", ""), styles["mono_cell"]),
                plain_para(q.get("kind", ""), styles["table_key"]),
                plain_para(str(q.get("line_no", "")), styles["table_cell"]),
                plain_para(q.get("severity", "LOW"), styles["table_cell"]),
                plain_para(clip_clean(q.get("description", ""), 200), styles["table_cell"]),
            ]
        )
    if len(q_rows) > 1:
        story.append(styled_table(q_rows, [26, 37, 14, 19, 82], styles))
    for kind, count in sorted(counts.items()):
        if count > shown[kind]:
            story.append(plain_para(f"{kind}: showing {shown[kind]} of {count:,} items.", styles["body_compact"]))

    story.append(sub_heading("5.2 Clock-Skew, Unverified Clocks & Late Ingestion", styles))
    clk_rows = [
        [
            plain_para("Finding", styles["table_hdr"]),
            plain_para("Source / Host", styles["table_hdr"]),
            plain_para("Confidence", styles["table_hdr"]),
            plain_para("Details", styles["table_hdr"]),
        ]
    ]
    for sf in skew_findings:
        clk_rows.append(
            [
                plain_para(sf.get("kind", ""), styles["table_key"]),
                plain_para(f"{sf.get('source','')}" + (f" / {sf['host']}" if sf.get("host") else ""), styles["table_cell"]),
                plain_para(sf.get("confidence", "LOW"), styles["table_cell"]),
                plain_para(clip_clean(sf.get("description", ""), 240), styles["table_cell"]),
            ]
        )
    for li in late_findings:
        clk_rows.append(
            [
                plain_para("LATE_INGEST", styles["table_key"]),
                plain_para(f"{li.get('source','')} / {li.get('host','')}", styles["table_cell"]),
                plain_para("HIGH", styles["table_cell"]),
                plain_para(clip_clean(li.get("description", ""), 240), styles["table_cell"]),
            ]
        )
    for oa in ord_anoms:
        clk_rows.append(
            [
                plain_para(oa.get("status", "ORDERING_ANOMALY"), styles["table_key"]),
                plain_para(f"{oa.get('cause_source','')} vs {oa.get('effect_source','')}", styles["table_cell"]),
                plain_para(oa.get("severity", "MEDIUM"), styles["table_cell"]),
                plain_para(clip_clean(oa.get("description", ""), 240), styles["table_cell"]),
            ]
        )
    if len(clk_rows) == 1:
        clk_rows.append([plain_para("No clock or ingestion anomalies detected.", styles["table_cell"]), "", "", ""])
    story.append(styled_table(clk_rows, [32.0, 34.0, 20.0, 92.0], styles))

    # =========================================================================
    # SECTION 6 — EVIDENCE GAPS & ENTITY RESOLUTION
    # =========================================================================
    story.extend(section_heading("6", STRUCTURED_OUTLINE[5], styles))
    story.append(sub_heading(f"6.1 Actionable Evidence Gaps ({len(gaps)} items)", styles))
    gap_rows = [
        [
            plain_para("Severity", styles["table_hdr"]),
            plain_para("Category", styles["table_hdr"]),
            plain_para("Title & Description", styles["table_hdr"]),
            plain_para("Expected Evidence", styles["table_hdr"]),
        ]
    ]
    for g in gaps:
        gap_rows.append(
            [
                plain_para(g.get("severity", "MEDIUM"), styles["table_key"]),
                plain_para(g.get("gap_category", "").replace("_", " ").title(), styles["table_cell"]),
                plain_para(f"{g['title']}\n{clip_clean(g['description'], 190)}", styles["table_cell"]),
                plain_para(clip_clean(g.get("expected_evidence_type", ""), 120), styles["table_cell"]),
            ]
        )
    story.append(styled_table(gap_rows, [18.0, 34.0, 82.0, 44.0], styles))

    story.append(sub_heading(f"6.2 Entity Resolution Candidates ({len(er_cands)} links; unmerged pending review)", styles))
    er_rows = [
        [
            plain_para("Classification", styles["table_hdr"]),
            plain_para("Entity A", styles["table_hdr"]),
            plain_para("Entity B", styles["table_hdr"]),
            plain_para("Score", styles["table_hdr"]),
            plain_para("Signals", styles["table_hdr"]),
        ]
    ]
    for c in er_cands:
        er_rows.append(
            [
                plain_para(c.get("classification", ""), styles["table_key"]),
                plain_para(f"{c['entity_a_value']}\n({c['entity_a_type']})", styles["table_cell"]),
                plain_para(f"{c['entity_b_value']}\n({c['entity_b_type']})", styles["table_cell"]),
                plain_para(f"{c['similarity_score']:.2f}", styles["table_cell"]),
                plain_para(clip_clean("; ".join(c.get("matching_attributes") or []), 180), styles["table_cell"]),
            ]
        )
    story.append(styled_table(er_rows, [41, 36, 36, 14, 51], styles))

    story.append(sub_heading(f"6.3 Per-IP Verdict Table ({len(ip_verdicts)} notable IPs)", styles))
    ipv_rows = [
        [
            plain_para("IP Address", styles["table_hdr"]),
            plain_para("Verdict", styles["table_hdr"]),
            plain_para("Roles", styles["table_hdr"]),
            plain_para("Accounts", styles["table_hdr"]),
            plain_para("First / Last Seen (UTC)", styles["table_hdr"]),
        ]
    ]
    for v in ip_verdicts:
        ipv_rows.append(
            [
                plain_para(v["ip"], styles["mono_cell"]),
                plain_para(v["verdict"], styles["table_key"]),
                plain_para(v["roles"], styles["table_cell"]),
                plain_para(", ".join(v["accounts"][:4]) or "-", styles["table_cell"]),
                plain_para(f"{_fmt_iso_short(v['first_seen'])}\n{_fmt_iso_short(v['last_seen'])}", styles["mono_cell"]),
            ]
        )
    story.append(styled_table(ipv_rows, [28.0, 30.0, 48.0, 32.0, 40.0], styles))

    # =========================================================================
    # SECTION 7 — LEVEL 2 CORRELATIONS & LEVEL 3 HYPOTHESES
    # =========================================================================
    if optional_sections[7]:
        story.extend(section_heading("7", STRUCTURED_OUTLINE[6], styles))
        c_rows = [
            [
                plain_para("ID / Phase", styles["table_hdr"]),
                plain_para("Sources", styles["table_hdr"]),
                plain_para("Join Keys", styles["table_hdr"]),
                plain_para("Score", styles["table_hdr"]),
                plain_para("Explanation", styles["table_hdr"]),
            ]
        ]
        for c in correlations:
            c_rows.append(
                [
                    plain_para(f"{c['id']}\n{c['phase']}", styles["mono_cell"]),
                    plain_para(", ".join(c["sources"]), styles["table_cell"]),
                    plain_para(", ".join(c["join_keys"]), styles["table_cell"]),
                    plain_para(f"{c['score']:.2f}", styles["table_cell"]),
                    plain_para(clip_clean(c["explanation"], 180), styles["table_cell"]),
                ]
            )
        story.append(styled_table(c_rows, [32.0, 30.0, 30.0, 14.0, 72.0], styles))
        story.append(Spacer(1, 3 * mm))

        for h in hypotheses:
            story.append(
                finding_card(
                    f"[{h['id']}] {h['title']}",
                    h.get("confidence", "HIGH"),
                    "info",
                    [
                        ("Stages Covered", f"{h['stage_count']} observations | " + ", ".join(h.get("tactics_covered") or h["stages_covered"])),
                        ("Summary", clip_clean(h["explanation"], 450)),
                        ("Unverified Assumptions", "; ".join(h.get("unverified_assumptions") or [])),
                        ("Guilt Probability", "False (investigative hypothesis for human examination only)"),
                    ],
                    styles,
                )
            )

    # =========================================================================
    # SECTION 8 — READINESS SCORE & METHODOLOGY
    # =========================================================================
    for hypothesis in hypotheses:
        story.append(sub_heading("Alternative explanations by finding", styles))
        for alt in hypothesis.get("alternative_explanations", []):
            text = f"{alt['finding_id']} - {alt['text']}" if isinstance(alt, dict) else alt
            story.append(plain_para(text, styles["body_compact"]))
    story.extend(section_heading("8", STRUCTURED_OUTLINE[7], styles))
    ri = sa.get("readiness_inputs", {})
    if readiness and not incomplete:
        rd_pairs = [
            ("Readiness Score", score_text),
            ("Parse Success Rate", f"{ri.get('parse_success_rate', 0.0)*100:.1f}%"),
            ("Entity Resolution Coverage", f"{ri.get('entity_resolution_coverage', 0.0)*100:.1f}%"),
            ("Clock-Sync Confidence", f"{ri.get('clock_sync_confidence', 0.0)*100:.1f}%"),
            ("Independent Sources Corroborating", f"{ri.get('independent_sources_count', 0)} ({', '.join(ri.get('independent_sources', []))})"),
            ("Meaningful Open Gaps", str(readiness.factors_json.get("open_gaps_count", 0))),
            ("Explainability Coverage", f"{ri.get('explainability_coverage', 1.0)*100:.1f}%"),
            ("Explanation", readiness.explanation),
        ]
        story.append(key_value_table(rd_pairs, styles, key_width_mm=56.0, val_width_mm=122.0))
    story.append(Spacer(1, 3 * mm))
    ev_rows = [
        [plain_para("Evidence ID", styles["table_hdr"]), plain_para("Filename", styles["table_hdr"]), plain_para("SHA-256 Digest", styles["table_hdr"])]
    ]
    for ev in evidence_files:
        ev_rows.append([plain_para(ev.id, styles["mono_cell"]), plain_para(ev.original_filename, styles["table_cell"]), plain_para(wrap_hash_tokens(ev.sha256_hash, 32), styles["mono_cell"])])
    story.append(styled_table(ev_rows, [32.0, 62.0, 84.0], styles))

    # =========================================================================
    # SECTION 9 - HUMAN REVIEW STATUS
    # =========================================================================
    story.extend(section_heading("9", STRUCTURED_OUTLINE[8], styles))
    story.append(plain_para(review_summary, styles["body_compact"]))
    reviewers = {a.target_id: a.reviewer for a in reversed(audit_logs) if a.target_type == "ECVE_FINDING"}
    rows = [[plain_para(k, styles["table_hdr"]) for k in ("Finding ID", "Decision", "Reviewer", "Reviewed UTC", "Note")]]
    for finding in reviews:
        if finding.review_status != "PENDING":
            rows.append([plain_para(value, styles["table_cell"]) for value in (
                finding.id, finding.review_status, reviewers.get(finding.id, "Unknown"),
                _fmt_utc(finding.reviewed_at), finding.reviewer_notes or "-")])
    if len(rows) > 1:
        story.append(styled_table(rows, [33, 26, 35, 31, 53], styles))
    if optional_sections[10]:
        story.extend(section_heading("10", STRUCTURED_OUTLINE[9], styles))
        story.append(
            plain_para(
                f"Repetitive event series are collapsed below to prevent multi-hundred-page bloat. "
                f"Every individual member event ID is exported once to the companion CSV file: {csv_path.name}.",
                styles["body_compact"],
            )
        )
        ser_rows = [
            [
                plain_para("Series ID", styles["table_hdr"]),
                plain_para("Label / Rule", styles["table_hdr"]),
                plain_para("Count", styles["table_hdr"]),
                plain_para("First .. Last Event", styles["table_hdr"]),
                plain_para("Time Span (UTC)", styles["table_hdr"]),
                plain_para("Description", styles["table_hdr"]),
            ]
        ]
        for s in series_aggs:
            ser_rows.append(
                [
                    plain_para(s["series_id"], styles["mono_cell"]),
                    plain_para(f"{s['label']} ({s['rule']})", styles["table_cell"]),
                    plain_para(str(s["event_count"]), styles["table_cell"]),
                    plain_para(f"{s['first_event_id']} .. {s['last_event_id']}", styles["mono_cell"]),
                    plain_para(f"{_fmt_iso_short(s['time_start'])}\n{_fmt_iso_short(s['time_end'])}", styles["mono_cell"]),
                    plain_para(clip_clean(s["description"], 120), styles["table_cell"]),
                ]
            )
        if series_aggs:
            story.append(styled_table(ser_rows, [28.0, 24.0, 14.0, 32.0, 32.0, 48.0], styles))
        if routine_alerts:
            story.append(sub_heading(f"SIEM closures without corroboration ({len(routine_alerts)})", styles))
            for alert in routine_alerts[:50]:
                story.append(plain_para(" | ".join(str(alert[key]) for key in ("event_id", "rule", "entity") if alert.get(key)), styles["body_compact"]))


    story.append(Spacer(1, 3 * mm))
    story.append(
        callout_box(
            "AUDIT & LIMITATIONS NOTICE",
            "Document header/footer framing lines were stored as asset metadata only and excluded from findings, entities, "
            "and undated claims. Exact duplicate retransmissions were excluded from timeline counts while retaining line references. "
            "Section 9 lists the human review decisions recorded at export.",
            styles,
            kind="neutral",
        )
    )

    doc.build(story, canvasmaker=make_numbered_canvas(investigation.id))
    return out_path


STRUCTURED_OUTLINE = [
    'Executive Summary',
    'Key Findings',
    'Reconstructed Incident Timeline (Corrected UTC vs Raw)',
    'Explained by Approved Context / Baseline',
    'Evidence Quality & Clock-Skew Findings',
    'Evidence Gaps and Entity Resolution',
    'Cross-Source Correlations and Hypotheses',
    'Readiness Score, Methodology & Evidence Integrity',
    'Human review status',
    'Appendix - Aggregated Event Series',
]
