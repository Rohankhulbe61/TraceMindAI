"""PDF Investigation Report Generator using ReportLab."""

from datetime import datetime, timezone
from pathlib import Path
from typing import List
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import (
    PageBreak,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)
from sqlalchemy.orm import Session

from app.config import settings
from app.models.entities import (
    ConsistencyFinding,
    ECVEFinding,
    EntityResolutionCandidate,
    EvidenceFile,
    EvidenceGap,
    FindingGroup,
    Investigation,
    InvestigationNarrative,
    ReadinessAssessment,
    ReviewAuditLog,
    TimelineEvent,
    UserProfile,
)
from app.services.provenance_service import log_provenance_event
from app.utils.security import resolve_safe_path


def _p(text: str, style) -> Paragraph:
    return Paragraph(escape(str(text or "")).replace("\n", "<br/>"), style)


def generate_investigation_pdf(db: Session, investigation: Investigation) -> Path:
    """Generate a structured executive cover + 10-section PDF report for an investigation."""
    settings.reports_dir.mkdir(parents=True, exist_ok=True)
    ts_slug = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    out_path = resolve_safe_path(
        settings.reports_dir, f"TraceMind_Report_{investigation.id}_{ts_slug}.pdf"
    )

    owner = db.query(UserProfile).filter(UserProfile.uid == investigation.owner_uid).first()

    evidence_files: List[EvidenceFile] = (
        db.query(EvidenceFile)
        .filter(EvidenceFile.investigation_id == investigation.id)
        .order_by(EvidenceFile.uploaded_at)
        .all()
    )
    ecve_findings: List[ECVEFinding] = (
        db.query(ECVEFinding)
        .filter(ECVEFinding.investigation_id == investigation.id)
        .order_by(ECVEFinding.ecve_level, ECVEFinding.created_at)
        .all()
    )
    timeline_events: List[TimelineEvent] = (
        db.query(TimelineEvent)
        .filter(TimelineEvent.investigation_id == investigation.id)
        .all()
    )
    consistency_findings: List[ConsistencyFinding] = (
        db.query(ConsistencyFinding)
        .filter(ConsistencyFinding.investigation_id == investigation.id)
        .all()
    )
    audit_logs: List[ReviewAuditLog] = (
        db.query(ReviewAuditLog)
        .filter(ReviewAuditLog.investigation_id == investigation.id)
        .order_by(ReviewAuditLog.created_at.desc())
        .all()
    )
    entity_candidates: List[EntityResolutionCandidate] = (
        db.query(EntityResolutionCandidate)
        .filter(EntityResolutionCandidate.investigation_id == investigation.id)
        .all()
    )
    evidence_gaps: List[EvidenceGap] = (
        db.query(EvidenceGap)
        .filter(EvidenceGap.investigation_id == investigation.id)
        .all()
    )
    finding_groups: List[FindingGroup] = (
        db.query(FindingGroup)
        .filter(FindingGroup.investigation_id == investigation.id)
        .all()
    )
    narrative = (
        db.query(InvestigationNarrative)
        .filter(InvestigationNarrative.investigation_id == investigation.id)
        .first()
    )
    readiness = (
        db.query(ReadinessAssessment)
        .filter(ReadinessAssessment.investigation_id == investigation.id)
        .first()
    )

    doc = SimpleDocTemplate(
        str(out_path),
        pagesize=A4,
        leftMargin=16 * mm,
        rightMargin=16 * mm,
        topMargin=18 * mm,
        bottomMargin=18 * mm,
        title=f"TraceMind AI Report - {investigation.id}",
    )

    styles = getSampleStyleSheet()
    h1 = ParagraphStyle(
        "TMH1", parent=styles["Heading1"], fontSize=16, textColor=colors.HexColor("#0B132B"), spaceAfter=8
    )
    h2 = ParagraphStyle(
        "TMH2", parent=styles["Heading2"], fontSize=12, textColor=colors.HexColor("#1E293B"), spaceBefore=12, spaceAfter=5
    )
    body = ParagraphStyle(
        "TMB", parent=styles["Normal"], fontSize=9.2, leading=13, textColor=colors.HexColor("#1E293B")
    )
    small = ParagraphStyle(
        "TMS", parent=styles["Normal"], fontSize=8, leading=11, textColor=colors.HexColor("#475569")
    )
    warn_box = ParagraphStyle(
        "TMWarn",
        parent=styles["Normal"],
        fontSize=8.8,
        leading=12,
        backColor=colors.HexColor("#FEF3C7"),
        borderColor=colors.HexColor("#D97706"),
        borderWidth=0.8,
        borderPadding=6,
        textColor=colors.HexColor("#78350F"),
    )

    story = []

    # Cover Page
    cover_title = ParagraphStyle(
        "TMCover", parent=styles["Heading1"], fontSize=22, leading=27, textColor=colors.HexColor("#10151D"), spaceAfter=6
    )
    cover_sub = ParagraphStyle(
        "TMCoverSub", parent=styles["Normal"], fontSize=11, leading=15, textColor=colors.HexColor("#526F8A"), spaceAfter=14
    )
    story.append(Spacer(1, 14 * mm))
    story.append(_p("TRACEMIND AI", cover_sub))
    story.append(_p("DIGITAL FORENSIC INTELLIGENCE REPORT", cover_title))
    story.append(
        _p(
            "An Integrated Explainable AI Framework for Cross-Source Digital Evidence Correlation, "
            "Cybercrime Timeline Reconstruction and Evidence Consistency Analysis.",
            body,
        )
    )
    story.append(Spacer(1, 8 * mm))

    reviewed_total = sum(1 for f in ecve_findings if f.review_status != "PENDING")
    accepted_total = sum(1 for f in ecve_findings if f.review_status == "ACCEPTED")
    cover_meta = [
        ["Case / Investigation ID", investigation.id],
        ["Case Title", investigation.title],
        ["Workspace Investigator", f"{owner.display_name} ({owner.email})" if owner else investigation.owner_uid],
        ["Workspace Role", owner.role if owner else "Cybercrime Investigator"],
        ["Report Generated (UTC)", datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")],
        ["Dataset Classification", "SYNTHETIC DEMONSTRATION DATA" if investigation.is_demo else "INVESTIGATION WORKSPACE DATA"],
    ]
    tbl_cover = Table([[_p(k, small), _p(v, body)] for k, v in cover_meta], colWidths=[48 * mm, 128 * mm])
    tbl_cover.setStyle(
        TableStyle(
            [
                ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#CBD5E1")),
                ("BACKGROUND", (0, 0), (0, -1), colors.HexColor("#EEF2F6")),
                ("PADDING", (0, 0), (-1, -1), 6),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ]
        )
    )
    story.append(tbl_cover)
    story.append(Spacer(1, 8 * mm))

    story.append(_p("Executive Summary", h2))
    exec_summary = (
        f"This dossier compiles {len(evidence_files)} ingested digital evidence artifact(s), "
        f"{len(timeline_events)} reconstructed ChronoTrace timeline event(s), "
        f"{len(consistency_findings)} EvidenceX consistency alert(s), and {len(ecve_findings)} tiered ECVE item(s). "
        f"Of the total ECVE items, {reviewed_total} have undergone human review ({accepted_total} marked ACCEPTED)."
    )
    story.append(_p(exec_summary, body))
    story.append(Spacer(1, 5 * mm))

    exec_kpis = [
        [_p("Evidence Files", small), _p("Timeline Events", small), _p("EvidenceX Alerts", small), _p("ECVE Findings", small), _p("Human Accepted", small)],
        [_p(str(len(evidence_files)), h2), _p(str(len(timeline_events)), h2), _p(str(len(consistency_findings)), h2), _p(str(len(ecve_findings)), h2), _p(str(accepted_total), h2)],
    ]
    tbl_kpi = Table(exec_kpis, colWidths=[35 * mm] * 5)
    tbl_kpi.setStyle(
        TableStyle(
            [
                ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#CBD5E1")),
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1A2430")),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                ("ALIGN", (0, 0), (-1, -1), "CENTER"),
                ("PADDING", (0, 0), (-1, -1), 5),
            ]
        )
    )
    story.append(tbl_kpi)
    story.append(Spacer(1, 6 * mm))

    if investigation.is_demo:
        story.append(
            _p(
                "NOTICE: SYNTHETIC DEMONSTRATION DATA — This report reflects an artificially generated scenario "
                "for demonstration and evaluation purposes.",
                warn_box,
            )
        )
        story.append(Spacer(1, 4))

    story.append(
        _p(
            "PROTOTYPE DISCLAIMER: TraceMind AI is an investigative assistance prototype. "
            "AI-generated correlations, timeline flags, and inconsistency alerts are decision-support aids only "
            "and must not be treated as certified forensic conclusions, factual truth, or criminal attribution.",
            warn_box,
        )
    )
    story.append(PageBreak())

    # 1. Investigation Overview
    story.append(_p("1. Investigation Overview", h2))
    overview_data = [
        ["Investigation ID", investigation.id],
        ["Title", investigation.title],
        ["Status", investigation.status],
        ["Created (UTC)", investigation.created_at.strftime("%Y-%m-%d %H:%M:%S") if investigation.created_at else "N/A"],
        ["Last Analyzed (UTC)", investigation.last_analyzed_at.strftime("%Y-%m-%d %H:%M:%S") if investigation.last_analyzed_at else "Not yet analyzed"],
        ["Description", investigation.description or "—"],
        ["Investigator Notes", investigation.notes or "—"],
    ]
    tbl_ov = Table([[_p(k, small), _p(v, body)] for k, v in overview_data], colWidths=[42 * mm, 134 * mm])
    tbl_ov.setStyle(
        TableStyle(
            [
                ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#CBD5E1")),
                ("BACKGROUND", (0, 0), (0, -1), colors.HexColor("#F1F5F9")),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("PADDING", (0, 0), (-1, -1), 5),
            ]
        )
    )
    story.append(tbl_ov)

    # 2. Evidence Inventory
    story.append(_p("2. Evidence Inventory & Integrity Hashes", h2))
    inv_rows = [[_p("ID", small), _p("Filename", small), _p("Format", small), _p("Size (B)", small), _p("SHA-256 Digest", small)]]
    for ev in evidence_files:
        inv_rows.append(
            [
                _p(ev.id, small),
                _p(ev.original_filename, small),
                _p(ev.file_format, small),
                _p(str(ev.file_size), small),
                _p(ev.sha256_hash, small),
            ]
        )
    if len(inv_rows) == 1:
        inv_rows.append([_p("No evidence files uploaded", small), "", "", "", ""])
    tbl_inv = Table(inv_rows, colWidths=[26 * mm, 42 * mm, 16 * mm, 20 * mm, 72 * mm])
    tbl_inv.setStyle(
        TableStyle(
            [
                ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#CBD5E1")),
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#0F172A")),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("PADDING", (0, 0), (-1, -1), 4),
            ]
        )
    )
    story.append(tbl_inv)

    # 3. Extracted Observations (ECVE Level 1)
    observed = [f for f in ecve_findings if f.ecve_level == "OBSERVED_FACT"]
    story.append(_p(f"3. Extracted Observations — ECVE Level 1 ({len(observed)} items)", h2))
    for f in observed[:20]:
        story.append(
            _p(
                f"<b>[{f.id}] {f.source_filename} ({f.page_or_timestamp})</b> — Status: {f.review_status}<br/>"
                f"{f.extracted_information[:260]}",
                body,
            )
        )
        story.append(Spacer(1, 3))
    if not observed:
        story.append(_p("No Level 1 observations recorded.", small))

    # 4. Related Evidence Findings (ECVE Level 2 & Level 3 AI Suggestions)
    correlated = [f for f in ecve_findings if f.ecve_level == "CORRELATED_FINDING"]
    hypotheses = [f for f in ecve_findings if f.ecve_level == "INVESTIGATIVE_HYPOTHESIS"]
    story.append(_p(f"4. AI-Assisted Correlated Findings & Hypotheses (Level 2: {len(correlated)}, Level 3: {len(hypotheses)})", h2))
    story.append(
        _p(
            "Note: Below findings are algorithmic suggestions generated by TraceMind Core and EvidenceX. "
            "Similarity scores represent cross-source overlap, NOT probability of factual truth.",
            small,
        )
    )
    for f in (correlated + hypotheses)[:20]:
        score_str = f" | Algorithmic Score S={f.algorithmic_score:.2f}" if f.algorithmic_score is not None else ""
        story.append(
            _p(
                f"<b>[{f.ecve_level}] {f.id}: {f.title}</b> (Human Review: <b>{f.review_status}</b>{score_str})<br/>"
                f"Method: {f.matching_methodology}<br/>"
                f"{f.extracted_information[:300]}",
                body,
            )
        )
        story.append(Spacer(1, 4))

    # 5. ChronoTrace Timeline
    story.append(PageBreak())
    story.append(_p(f"5. ChronoTrace Incident Timeline ({len(timeline_events)} events)", h2))
    tl_rows = [[_p("Original Time", small), _p("Normalized UTC", small), _p("Status", small), _p("Source", small), _p("Event Description", small)]]
    for te in timeline_events[:35]:
        tl_rows.append(
            [
                _p(te.original_timestamp or "MISSING", small),
                _p(te.normalized_timestamp.strftime("%Y-%m-%d %H:%M") if te.normalized_timestamp else "—", small),
                _p(te.timestamp_status, small),
                _p(f"{te.source_filename} ({te.source_location})", small),
                _p(te.description[:150], small),
            ]
        )
    if len(tl_rows) == 1:
        tl_rows.append([_p("No timeline events", small), "", "", "", ""])
    tbl_tl = Table(tl_rows, colWidths=[30 * mm, 26 * mm, 28 * mm, 34 * mm, 58 * mm])
    tbl_tl.setStyle(
        TableStyle(
            [
                ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#CBD5E1")),
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1E293B")),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("PADDING", (0, 0), (-1, -1), 3.5),
            ]
        )
    )
    story.append(tbl_tl)

    # 6. EvidenceX Inconsistency Analysis
    story.append(_p(f"6. EvidenceX Inconsistency Analysis ({len(consistency_findings)} items)", h2))
    for cf in consistency_findings:
        story.append(
            _p(
                f"<b>[{cf.id}] {cf.inconsistency_type} ({cf.severity} Review Priority) — {cf.title}</b> | Human Review: {cf.review_status}<br/>"
                f"Source A: {cf.record_a_source} ({cf.record_a_location}) -> {cf.record_a_summary[:160]}<br/>"
                + (
                    f"Source B: {cf.record_b_source} ({cf.record_b_location}) -> {(cf.record_b_summary or '')[:160]}<br/>"
                    if cf.record_b_source
                    else ""
                )
                + f"Explanation: {cf.explanation}",
                body,
            )
        )
        story.append(Spacer(1, 4))
    if not consistency_findings:
        story.append(_p("No inconsistencies flagged.", small))

    # 7. Human Verification Decisions & Audit Trail
    reviewed = [f for f in ecve_findings if f.review_status != "PENDING"]
    story.append(_p(f"7. Human Verification Decisions ({len(reviewed)} reviewed ECVE items, {len(audit_logs)} audit events)", h2))
    for f in reviewed:
        story.append(
            _p(
                f"<b>{f.id} ({f.ecve_level})</b> -> Decision: <b>{f.review_status}</b> | "
                f"Reviewer Notes: {f.reviewer_notes or 'None'} | Reviewed At: {f.reviewed_at}",
                body,
            )
        )
    if not reviewed:
        story.append(_p("All findings currently remain PENDING human verification.", small))

    # 7B. Evidence Gap Analysis, Entity Resolution, Narrative & Readiness
    story.append(_p(f"7B. Evidence Gap Analysis ({len(evidence_gaps)} gaps detected)", h2))
    if readiness:
        story.append(
            _p(
                f"<b>Investigation Readiness:</b> {readiness.readiness_label} (Score: {readiness.readiness_score}/100) — {readiness.explanation}",
                body,
            )
        )
        story.append(Spacer(1, 4))
    for gap in evidence_gaps[:25]:
        story.append(
            _p(
                f"<b>[{gap.id}] {gap.gap_category} ({gap.severity}) — Status: {gap.resolution_status}</b><br/>"
                f"{gap.title}<br/>Expected Evidence: {gap.expected_evidence_type}<br/>"
                + (f"Reviewer Notes: {gap.reviewer_notes}" if gap.reviewer_notes else "Requires further verification."),
                body,
            )
        )
        story.append(Spacer(1, 3))
    if not evidence_gaps:
        story.append(_p("No evidence gaps detected in the current analysis run.", small))

    story.append(_p(f"7C. Cross-Source Entity Resolution & Deduplicated Groups ({len(entity_candidates)} candidates, {len(finding_groups)} groups)", h2))
    for cand in entity_candidates[:20]:
        story.append(
            _p(
                f"<b>{cand.entity_a_value}</b> ({cand.entity_a_type}) &lt;-&gt; <b>{cand.entity_b_value}</b> ({cand.entity_b_type}) | "
                f"Similarity: {cand.similarity_score:.2f} | Status: <b>{cand.verification_status}</b> | {cand.matching_methodology}",
                small,
            )
        )
    if narrative and narrative.edited_summary:
        story.append(_p("7D. Investigator Narrative Summary", h2))
        story.append(_p(narrative.edited_summary[:2500], body))

    # 8. Source References
    story.append(_p("8. Source References", h2))
    story.append(
        _p(
            "Every finding, timeline event, and graph edge in this report preserves a direct pointer to its source "
            "Evidence ID, filename, and page/row/line/header index stored in the TraceMind AI database.",
            body,
        )
    )

    # 9. Methodology
    story.append(_p("9. Methodology", h2))
    story.append(
        _p(
            "1) SHA-256 digest verification and immutable original copy preservation; extraction performed solely on working copies. "
            "2) Multi-format parsing (PyMuPDF, email parser, python-docx, CSV/TXT). "
            "3) Hybrid spaCy + deterministic forensic identifier extraction. "
            "4) Cross-source correlation using S = wE*E + wM*M + wT*T (renormalized explicitly when timestamps are missing). "
            "5) ChronoTrace UTC normalization preserving raw timestamps. "
            "6) EvidenceX rule-assisted structured comparison and ECVE 3-tier classification.",
            body,
        )
    )

    # 10. Limitations
    story.append(_p("10. Limitations", h2))
    story.append(
        _p(
            "This system is a 36-hour hackathon investigative-assistance prototype, NOT a certified digital forensics acquisition "
            "or legal chain-of-custody platform. Algorithmic correlation scores indicate textual, entity, or temporal proximity only "
            "and must never be interpreted as probabilities of guilt, tampering, or factual truth. Timestamp discrepancies may stem "
            "from clock skew, timezone omissions, or logging delays. All findings require independent verification by qualified investigators.",
            body,
        )
    )

    doc.build(story)
    report_details: Dict[str, Any] = {
        "filename": out_path.name,
        "evidence_count": len(evidence_files),
        "gap_count": len(evidence_gaps),
    }
    if settings.is_durable_object_storage:
        from app.services.storage_service import build_object_key, store_object_bytes

        report_key = build_object_key("reports", investigation.id, out_path.name)
        backend_name, report_ref = store_object_bytes(report_key, out_path.read_bytes(), "application/pdf")
        if report_ref:
            report_details["storage_backend"] = backend_name
            report_details["report_storage_ref"] = report_ref
    log_provenance_event(
        db,
        investigation_id=investigation.id,
        owner_uid=investigation.owner_uid,
        action_type="REPORT_GENERATED",
        title=f"Generated forensic dossier PDF '{out_path.name}'",
        integrity_status="VERIFIED",
        actor=owner.display_name if owner and owner.display_name else "Lead Investigator",
        details=report_details,
    )
    db.commit()
    return out_path
