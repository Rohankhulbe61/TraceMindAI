"""PDF Investigation Dossier Generator using TraceMind AI's ReportLab Design System."""

from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
import re
from typing import Any, Dict, List, Optional, Tuple

from reportlab.lib.units import mm
from reportlab.platypus import NextPageTemplate, PageBreak, Paragraph, Spacer, Table, TableStyle
from sqlalchemy.orm import Session

from app.config import settings
from app.models.entities import (
    ConsistencyFinding,
    ECVEFinding,
    EntityResolutionCandidate,
    EvidenceFile,
    EvidenceGap,
    EvidenceProvenanceEvent,
    EvidenceRecord,
    FindingGroup,
    Investigation,
    InvestigationNarrative,
    ReadinessAssessment,
    ReviewAuditLog,
    TimelineEvent,
    UserProfile,
)
from app.services.evidence_classification import classify_evidence_role, split_evidence_population
from app.services.provenance_service import log_provenance_event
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
    markdown_blocks_to_flowables,
    markup_para,
    plain_para,
    resolve_semantic_key,
    safe_escape,
    section_heading,
    styled_table,
    sub_heading,
    wrap_hash_tokens,
)
from app.utils.security import resolve_safe_path

_CASE_ID_RE = re.compile(r"\b(TM-\d{4}-\d{2,6}|CASE-\d{4}-\d{2,6})\b", re.IGNORECASE)
_SEVERITY_ORDER = {"HIGH": 0, "CRITICAL": 0, "MEDIUM": 1, "LOW": 2}


def _fmt_utc(dt: Optional[datetime], fallback: str = "N/A") -> str:
    if dt is None:
        return fallback
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    else:
        dt = dt.astimezone(timezone.utc)
    return dt.strftime("%Y-%m-%d %H:%M:%S UTC")


def _fmt_bytes(size: int) -> str:
    if size < 1024:
        return f"{size} B"
    if size < 1024 * 1024:
        return f"{size / 1024.0:.1f} KB"
    return f"{size / (1024.0 * 1024.0):.2f} MB"


def _extract_case_reference(investigation: Investigation) -> str:
    for text in (investigation.title or "", investigation.notes or "", investigation.description or ""):
        m = _CASE_ID_RE.search(text)
        if m:
            return m.group(1).upper()
    return investigation.id


def _timeline_validity_display(te: TimelineEvent) -> Tuple[str, str]:
    """Return human-readable (validity_label, semantic_key) distinguishing explicit vs assumed TZ vs undated."""
    if te.timestamp_status == "MISSING_TIMESTAMP" or te.normalized_timestamp is None:
        return "UNDATED CLAIM", "warning"
    if te.timestamp_status == "DISCREPANCY_FLAGGED":
        return "FLAGGED DISCREPANCY", "critical"
    tz = (te.timezone_info or "").lower()
    if "assumed" in tz:
        return "ASSUMED TZ (UTC EST.)", "medium"
    return "VERIFIED TZ", "verified"


def _readiness_method_text(readiness: Optional[ReadinessAssessment]) -> str:
    if not readiness:
        return "Not yet computed (run full analysis pipeline)."
    expl = readiness.explanation or ""
    if "linear-scoring-fallback" in expl or "Deterministic weighted linear fallback" in expl:
        return "Deterministic weighted linear fallback (linear-scoring-fallback; scikit-learn unavailable in runtime)"
    if "sklearn-Ridge+LogisticRegression" in expl:
        return "ML-calibrated readiness model (sklearn-Ridge+LogisticRegression) with deterministic guardrails"
    return "Calibrated readiness scoring with deterministic forensic guardrails"


def _latest_runtime_telemetry(
    db: Session, investigation_id: str
) -> Dict[str, Any]:
    evt = (
        db.query(EvidenceProvenanceEvent)
        .filter(
            EvidenceProvenanceEvent.investigation_id == investigation_id,
            EvidenceProvenanceEvent.action_type == "ANALYSIS_COMPLETED",
        )
        .order_by(EvidenceProvenanceEvent.created_at.desc())
        .first()
    )
    return dict(evt.details_json or {}) if evt else {}


def generate_investigation_pdf(db: Session, investigation: Investigation) -> Path:
    """Generate a TraceMind AI forensic intelligence dossier PDF with cover, executive summary, and 12 sections."""
    ipdr_narrative = db.query(InvestigationNarrative).filter_by(investigation_id=investigation.id).first()
    ipdr_analysis = (ipdr_narrative.sections_json or {}).get("ipdr_analysis") if ipdr_narrative else None
    if ipdr_analysis:
        from app.services.ipdr_report_service import build_ipdr_pdf
        return build_ipdr_pdf(investigation, ipdr_analysis)
    settings.reports_dir.mkdir(parents=True, exist_ok=True)
    generated_at = datetime.now(timezone.utc)
    ts_slug = generated_at.strftime("%Y%m%d_%H%M%S_%f")
    out_path = resolve_safe_path(
        settings.reports_dir, f"TraceMind_Report_{investigation.id}_{ts_slug}.pdf"
    )

    owner = db.query(UserProfile).filter(UserProfile.uid == investigation.owner_uid).first()

    all_evidence_files: List[EvidenceFile] = (
        db.query(EvidenceFile)
        .filter(EvidenceFile.investigation_id == investigation.id)
        .order_by(EvidenceFile.uploaded_at)
        .all()
    )
    population = split_evidence_population(all_evidence_files)
    incident_files: List[EvidenceFile] = population["incident_files"]
    doc_files: List[EvidenceFile] = population["documentation_files"]
    archive_files: List[EvidenceFile] = population["archive_containers"]
    extracted_files: List[EvidenceFile] = population["extracted_files"]
    incident_ids = population["incident_evidence_ids"]
    doc_ids = population["documentation_ids"]
    archive_by_id = {ev.id: ev for ev in archive_files}

    all_records: List[EvidenceRecord] = (
        db.query(EvidenceRecord)
        .filter(EvidenceRecord.investigation_id == investigation.id)
        .order_by(EvidenceRecord.evidence_id, EvidenceRecord.record_index)
        .all()
    )
    incident_records = [r for r in all_records if r.evidence_id in incident_ids]
    records_by_ev: Dict[str, List[EvidenceRecord]] = {}
    for rec in all_records:
        records_by_ev.setdefault(rec.evidence_id, []).append(rec)

    all_ecve: List[ECVEFinding] = (
        db.query(ECVEFinding)
        .filter(ECVEFinding.investigation_id == investigation.id)
        .order_by(ECVEFinding.ecve_level, ECVEFinding.created_at)
        .all()
    )
    # Unified snapshot filtering: exclude any legacy pre-fix observations/findings tied strictly to documentation
    ecve_findings = [
        f for f in all_ecve
        if not (f.ecve_level == "OBSERVED_FACT" and set(f.evidence_ids_json or []) <= doc_ids)
    ]

    all_timeline: List[TimelineEvent] = (
        db.query(TimelineEvent)
        .filter(TimelineEvent.investigation_id == investigation.id)
        .all()
    )
    timeline_events = [t for t in all_timeline if t.evidence_id in incident_ids or not doc_ids]
    if doc_ids:
        timeline_events = [t for t in all_timeline if t.evidence_id not in doc_ids]

    all_consistency: List[ConsistencyFinding] = (
        db.query(ConsistencyFinding)
        .filter(ConsistencyFinding.investigation_id == investigation.id)
        .all()
    )
    consistency_findings = [
        cf
        for cf in all_consistency
        if cf.record_a_evidence_id not in doc_ids and (cf.record_b_evidence_id not in doc_ids)
    ]
    consistency_findings.sort(key=lambda c: (_SEVERITY_ORDER.get((c.severity or "").upper(), 3), c.inconsistency_type, c.id))

    audit_logs: List[ReviewAuditLog] = (
        db.query(ReviewAuditLog)
        .filter(ReviewAuditLog.investigation_id == investigation.id)
        .order_by(ReviewAuditLog.created_at.desc())
        .all()
    )
    entity_candidates: List[EntityResolutionCandidate] = (
        db.query(EntityResolutionCandidate)
        .filter(EntityResolutionCandidate.investigation_id == investigation.id)
        .order_by(EntityResolutionCandidate.similarity_score.desc())
        .all()
    )
    evidence_gaps: List[EvidenceGap] = (
        db.query(EvidenceGap)
        .filter(EvidenceGap.investigation_id == investigation.id)
        .all()
    )
    evidence_gaps.sort(key=lambda g: (_SEVERITY_ORDER.get((g.severity or "").upper(), 3), g.gap_category, g.id))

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

    # WI-13: Findings-first executive dossier (<=80 pages) + companion CSV for structured-log cases
    structured_analysis = (
        (narrative.sections_json or {}).get("structured_analysis")
        if narrative and isinstance(narrative.sections_json, dict)
        else None
    )
    if structured_analysis:
        if readiness is None:
            from app.services.readiness_service import compute_readiness_assessment
            readiness = compute_readiness_assessment(
                db, investigation.id, evidence_files=incident_files, timeline_events=timeline_events,
                consistency_findings=consistency_findings, ecve_findings=ecve_findings,
                entity_candidates=entity_candidates, evidence_gaps=evidence_gaps,
                structured_inputs=structured_analysis.get("readiness_inputs"))
        from app.services.structured_report_builder import build_structured_investigation_pdf

        csv_path = resolve_safe_path(
            settings.reports_dir, f"TraceMind_Series_{investigation.id}_{ts_slug}.csv"
        )
        build_structured_investigation_pdf(
            out_path=out_path,
            csv_path=csv_path,
            investigation=investigation,
            owner=owner,
            evidence_files=incident_files,
            sa=structured_analysis, reviews=ecve_findings, audit_logs=audit_logs,
            readiness=readiness,
            generated_at=generated_at,
        )
        log_provenance_event(
            db,
            investigation_id=investigation.id,
            owner_uid=investigation.owner_uid,
            action_type="REPORT_GENERATED",
            title=f"Generated structured-log intelligence dossier PDF '{out_path.name}'",
            integrity_status="VERIFIED",
            actor=owner.display_name if owner and owner.display_name else "Lead Investigator",
            details={
                "filename": out_path.name,
                "series_csv": csv_path.name,
                "incident_evidence_count": len(incident_files),
                "gap_count": len(structured_analysis.get("gaps", [])),
            },
        )
        db.commit()
        return out_path

    telemetry = _latest_runtime_telemetry(db, investigation.id)

    styles = build_report_styles()
    doc = ForensicDossierDocTemplate(
        str(out_path),
        investigation_id=investigation.id,
        title=f"TraceMind AI Report - {investigation.id}",
    )

    story: List[Any] = []

    # Unified derived metrics shared across Executive Summary & Sections 1..12
    observed = [f for f in ecve_findings if f.ecve_level == "OBSERVED_FACT"]
    correlated = [f for f in ecve_findings if f.ecve_level == "CORRELATED_FINDING"]
    hypotheses = [f for f in ecve_findings if f.ecve_level == "INVESTIGATIVE_HYPOTHESIS"]

    dated_events = sorted(
        [te for te in timeline_events if te.normalized_timestamp is not None and te.timestamp_status != "MISSING_TIMESTAMP"],
        key=lambda e: (e.normalized_timestamp.replace(tzinfo=timezone.utc) if e.normalized_timestamp.tzinfo is None else e.normalized_timestamp.astimezone(timezone.utc), e.source_filename),
    )
    undated_claims = [te for te in timeline_events if te.normalized_timestamp is None or te.timestamp_status == "MISSING_TIMESTAMP"]
    flagged_tl = [te for te in timeline_events if te.timestamp_status == "DISCREPANCY_FLAGGED"]

    pending_ecve = sum(1 for f in ecve_findings if f.review_status == "PENDING")
    accepted_ecve = sum(1 for f in ecve_findings if f.review_status == "ACCEPTED")
    rejected_ecve = sum(1 for f in ecve_findings if f.review_status == "REJECTED")
    inconclusive_ecve = sum(1 for f in ecve_findings if f.review_status == "INCONCLUSIVE")
    reviewed_ecve = [f for f in ecve_findings if f.review_status != "PENDING"]

    open_gaps = [g for g in evidence_gaps if g.resolution_status in {"NEW", "UNDER_REVIEW", "INCONCLUSIVE"}]
    high_gaps = [g for g in open_gaps if (g.severity or "").upper() == "HIGH"]
    high_cf = [c for c in consistency_findings if (c.severity or "").upper() == "HIGH"]

    case_ref = _extract_case_reference(investigation)
    investigator_display = f"{owner.display_name} ({owner.email})" if owner and owner.email else (owner.display_name if owner else investigation.owner_uid)
    investigator_role = owner.role if owner else "Cybercrime Investigator"
    classification_label = "SYNTHETIC DEMONSTRATION DATA" if investigation.is_demo else "INVESTIGATION WORKSPACE DATA"

    # =========================================================================
    # PAGE 1 — COVER PAGE (Dark Graphite + Champagne Brand Hierarchy)
    # =========================================================================
    story.append(plain_para("DIGITAL FORENSIC INTELLIGENCE REPORT", styles["cover_kicker"]))
    story.append(
        plain_para(
            "An Integrated Explainable AI Framework for Cross-Source Digital Evidence Correlation, "
            "Cybercrime Timeline Reconstruction and Evidence Consistency Analysis.",
            styles["cover_subtitle"],
        )
    )
    story.append(Spacer(1, 7 * mm))
    story.append(plain_para(investigation.title, styles["cover_case_title"]))
    story.append(Spacer(1, 8 * mm))

    cover_rows = [
        ("INVESTIGATION ID", investigation.id),
        ("CASE REFERENCE", case_ref),
        ("CLASSIFICATION", classification_label),
        ("INVESTIGATOR", f"{investigator_display} | {investigator_role}"),
        ("GENERATED (UTC)", _fmt_utc(generated_at)),
        ("LAST ANALYZED (UTC)", _fmt_utc(investigation.last_analyzed_at, "Pending analysis run")),
    ]
    tbl_cover = Table(
        [[plain_para(k, styles["cover_meta_key"]), plain_para(v, styles["cover_meta_val"])] for k, v in cover_rows],
        colWidths=[48 * mm, 126 * mm],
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
            "INVESTIGATIVE-ASSISTANCE DISCLAIMER: TraceMind AI is a decision-support framework designed to assist "
            "human investigators in correlating evidence, reconstructing timelines, and surfacing potential inconsistencies. "
            "Algorithmic scores reflect feature proximity only and must never be construed as proof of factual truth, "
            "tampering, identity, or criminal attribution.",
            styles["cover_disclaimer"],
        )
    )
    story.append(NextPageTemplate("interior"))
    story.append(PageBreak())

    # =========================================================================
    # PAGE 2 — EXECUTIVE SUMMARY
    # =========================================================================
    story.extend(section_heading("", LEGACY_OUTLINE[0], styles))

    archive_note = (
        f"This intelligence dossier summarizes {len(incident_files)} incident evidence artifact(s) "
        + (
            f"extracted from {len(archive_files)} uploaded ZIP container(s) ({len(extracted_files)} total extracted files, excluding {len(doc_files)} documentation/reference file(s)) "
            if archive_files
            else (f"(excluding {len(doc_files)} documentation/reference file(s)) " if doc_files else "")
        )
        + f"yielding {len(incident_records)} parsed incident record(s)."
    )
    story.append(plain_para(archive_note, styles["body"]))
    story.append(
        plain_para(
            f"ChronoTrace reconstructed {len(dated_events)} timestamped incident event(s) alongside "
            f"{len(undated_claims)} undated narrative claim(s). EvidenceX identified {len(consistency_findings)} "
            f"consistency alert(s) ({len(high_cf)} high severity), while ECVE organized {len(ecve_findings)} findings "
            f"({len(observed)} Level 1 observations, {len(correlated)} Level 2 correlations across {len(finding_groups)} grouped cluster(s), "
            f"and {len(hypotheses)} Level 3 investigative hypotheses). Investigator review stands at {len(reviewed_ecve)}/{len(ecve_findings)} ECVE items "
            f"({accepted_ecve} accepted), with {len(open_gaps)} unresolved evidence gap(s) ({len(high_gaps)} high severity).",
            styles["body"],
        )
    )
    story.append(Spacer(1, 3 * mm))

    ts_comp_pct = round((len(dated_events) / len(timeline_events)) * 100.0, 1) if timeline_events else 0.0
    readiness_str = (
        f"{readiness.readiness_score:.1f}/100 ({readiness.readiness_label})"
        if readiness
        else "Not computed"
    )
    exec_rows = [
        [
            plain_para("Domain", styles["table_hdr"]),
            plain_para("Snapshot Metric", styles["table_hdr"]),
            plain_para("Breakdown & Analytical Notes", styles["table_hdr"]),
        ],
        [
            plain_para("Evidence Intake", styles["table_key"]),
            plain_para(f"{len(incident_files)} Incident File(s)", styles["table_cell"]),
            plain_para(
                f"Archive Containers: {len(archive_files)} | Extracted Files: {len(extracted_files)} | "
                f"Documentation/Ref Files: {len(doc_files)} | Incident Records: {len(incident_records)}",
                styles["table_cell"],
            ),
        ],
        [
            plain_para("ChronoTrace Timeline", styles["table_key"]),
            plain_para(f"{len(dated_events)} Timed / {len(undated_claims)} Undated", styles["table_cell"]),
            plain_para(
                f"Timestamp Completeness: {ts_comp_pct}% ({len(dated_events)}/{len(timeline_events)} eligible incident items) | "
                f"Flagged Discrepancies: {len(flagged_tl)}",
                styles["table_cell"],
            ),
        ],
        [
            plain_para("EvidenceX Alerts", styles["table_key"]),
            plain_para(f"{len(consistency_findings)} Total Alerts", styles["table_cell"]),
            plain_para(
                f"High: {len(high_cf)} | Medium: {sum(1 for c in consistency_findings if (c.severity or '').upper() == 'MEDIUM')} | "
                f"Low: {sum(1 for c in consistency_findings if (c.severity or '').upper() == 'LOW')}",
                styles["table_cell"],
            ),
        ],
        [
            plain_para("ECVE Findings", styles["table_key"]),
            plain_para(f"{len(ecve_findings)} Tiered Items", styles["table_cell"]),
            plain_para(
                f"Level 1 Observations: {len(observed)} | Level 2 Correlations: {len(correlated)} ({len(finding_groups)} group(s)) | "
                f"Level 3 Hypotheses: {len(hypotheses)}",
                styles["table_cell"],
            ),
        ],
        [
            plain_para("Human Verification", styles["table_key"]),
            plain_para(f"{len(reviewed_ecve)} / {len(ecve_findings)} Reviewed", styles["table_cell"]),
            plain_para(
                f"Pending: {pending_ecve} | Accepted: {accepted_ecve} | Rejected: {rejected_ecve} | "
                f"Inconclusive: {inconclusive_ecve} | Audit Log Events: {len(audit_logs)}",
                styles["table_cell"],
            ),
        ],
        [
            plain_para("Unresolved Gaps", styles["table_key"]),
            plain_para(f"{len(open_gaps)} Open ({len(high_gaps)} High)", styles["table_cell"]),
            plain_para(
                f"Total Gaps: {len(evidence_gaps)} | Candidate Entity Links: {len(entity_candidates)} "
                f"({sum(1 for c in entity_candidates if c.verification_status == 'CONFIRMED')} confirmed)",
                styles["table_cell"],
            ),
        ],
        [
            plain_para("Readiness Score", styles["table_key"]),
            plain_para(readiness_str, styles["table_cell"]),
            plain_para(_readiness_method_text(readiness), styles["table_cell"]),
        ],
    ]
    story.append(styled_table(exec_rows, [36.0, 42.0, 100.0], styles))
    story.append(Spacer(1, 5 * mm))

    if investigation.is_demo:
        story.append(
            callout_box(
                "NOTICE: SYNTHETIC DEMONSTRATION DATASET",
                "This workspace contains fictional scenario records generated for digital forensics evaluation and software testing.",
                styles,
                kind="warning",
            )
        )
        story.append(Spacer(1, 3 * mm))

    story.append(
        callout_box(
            "PROTOTYPE INVESTIGATIVE-ASSISTANCE DISCLAIMER",
            "TraceMind AI is an explainable investigative-assistance prototype. All automated correlations, severity tiers, "
            "and hypotheses are non-evidentiary analytical leads requiring independent human verification against original records.",
            styles,
            kind="neutral",
        )
    )
    story.append(PageBreak())

    # =========================================================================
    # SECTION 1 — INVESTIGATION OVERVIEW
    # =========================================================================
    story.extend(section_heading("1", LEGACY_OUTLINE[1], styles))
    ov_pairs = [
        ("Investigation ID", investigation.id),
        ("Case Reference", case_ref),
        ("Investigation Title", investigation.title),
        ("Current Status", investigation.status),
        ("Created (UTC)", _fmt_utc(investigation.created_at)),
        ("Last Analyzed (UTC)", _fmt_utc(investigation.last_analyzed_at, "Not yet analyzed")),
        ("Investigator", investigator_display),
        ("Investigator Role", investigator_role),
    ]
    story.append(key_value_table(ov_pairs, styles))
    story.append(Spacer(1, 4 * mm))

    story.append(sub_heading("1.1 Case Description", styles))
    story.extend(markdown_blocks_to_flowables(investigation.description or "No case description provided.", styles))

    story.append(sub_heading("1.2 Investigator Notes", styles))
    story.extend(markdown_blocks_to_flowables(investigation.notes or "No investigator notes recorded.", styles))

    # =========================================================================
    # SECTION 2 — EVIDENCE INVENTORY AND INTEGRITY
    # =========================================================================
    story.extend(section_heading("2", LEGACY_OUTLINE[2], styles))
    story.append(
        plain_para(
            "Evidence artifacts are hashed (SHA-256) upon intake, stored as immutable originals, and processed strictly on "
            "isolated working copies. ZIP archives are recorded as container artifacts; documentation files (such as README notes) "
            "are catalogued separately from incident evidence so analytical counts are never inflated.",
            styles["body"],
        )
    )

    pop_rows = [
        [
            plain_para("Artifact Category", styles["table_hdr"]),
            plain_para("Count", styles["table_hdr"]),
            plain_para("Analytical Inclusion", styles["table_hdr"]),
        ],
        [
            plain_para("Uploaded Archive Containers (.ZIP)", styles["table_key"]),
            plain_para(str(len(archive_files)), styles["table_cell"]),
            plain_para("Container metadata & SHA-256 preserved; excluded from text/timeline/entity extraction", styles["table_cell"]),
        ],
        [
            plain_para("Extracted Files from Archive(s)", styles["table_key"]),
            plain_para(str(len(extracted_files)), styles["table_cell"]),
            plain_para("Independently hashed & traced to parent archive ID and relative path", styles["table_cell"]),
        ],
        [
            plain_para("Documentation / Reference Files", styles["table_key"]),
            plain_para(str(len(doc_files)), styles["table_cell"]),
            plain_para("Catalogued in inventory; excluded from timeline events, entity NER, and readiness coverage", styles["table_cell"]),
        ],
        [
            plain_para("Incident Evidence Artifacts (Analyzed)", styles["table_key"]),
            plain_para(str(len(incident_files)), styles["table_cell"]),
            plain_para("Active analytical corpus for TraceMind Core, ChronoTrace, EvidenceX, and ECVE", styles["table_cell"]),
        ],
    ]
    story.append(styled_table(pop_rows, [64.0, 20.0, 94.0], styles))
    story.append(Spacer(1, 4 * mm))

    role_label_map = {
        "ARCHIVE_CONTAINER": "Archive Container",
        "DOCUMENTATION": "Documentation / Ref",
        "INCIDENT_EVIDENCE": "Incident Artifact",
    }
    inv_rows = [
        [
            plain_para("Evidence ID", styles["table_hdr"]),
            plain_para("Filename & Role", styles["table_hdr"]),
            plain_para("Format & Size", styles["table_hdr"]),
            plain_para("Integrity / Archive Parent", styles["table_hdr"]),
            plain_para("SHA-256 Digest", styles["table_hdr"]),
        ]
    ]
    ordered_evidence = incident_files + doc_files + archive_files
    for ev in ordered_evidence:
        role = classify_evidence_role(ev)
        parent_ev = archive_by_id.get(ev.parent_archive_id or "")
        parent_txt = (
            f"Parent: {ev.parent_archive_id} ({parent_ev.original_filename})"
            if ev.parent_archive_id and parent_ev
            else (f"Parent: {ev.parent_archive_id}" if ev.parent_archive_id else "Direct upload")
        )
        inv_rows.append(
            [
                plain_para(ev.id, styles["mono_cell"]),
                plain_para(f"{ev.original_filename}\n[{role_label_map.get(role, role)}]", styles["table_cell"]),
                plain_para(f"{ev.file_format}\n{_fmt_bytes(ev.file_size or 0)}", styles["table_cell"]),
                plain_para(f"{ev.processing_status}\n{parent_txt}", styles["table_cell"]),
                plain_para(wrap_hash_tokens(ev.sha256_hash, 32), styles["mono_cell"]),
            ]
        )
    if len(inv_rows) == 1:
        inv_rows.append([plain_para("No evidence artifacts ingested.", styles["table_cell"]), "", "", "", ""])
    story.append(styled_table(inv_rows, [28.5, 36.5, 20.0, 36.0, 57.0], styles))

    # =========================================================================
    # SECTION 3 — EXTRACTED OBSERVATIONS (ECVE LEVEL 1)
    # =========================================================================
    story.extend(section_heading("3", LEGACY_OUTLINE[3], styles))
    story.append(
        plain_para(
            "Level 1 items represent direct factual excerpts from incident artifacts. Quoted source statements are strictly separated "
            "from machine-extracted entities so investigators can verify automated extractions against original records.",
            styles["body"],
        )
    )
    if doc_files:
        story.append(
            plain_para(
                f"Note: Documentation file(s) ({', '.join(d.original_filename for d in doc_files)}) are excluded from Level 1 incident observations.",
                styles["meta"],
            )
        )
        story.append(Spacer(1, 2 * mm))

    obs_rows = [
        [
            plain_para("Finding ID", styles["table_hdr"]),
            plain_para("Source & Ref", styles["table_hdr"]),
            plain_para("Source Time", styles["table_hdr"]),
            plain_para("Explicit Source Statement", styles["table_hdr"]),
            plain_para("Extracted Entities (Verify)", styles["table_hdr"]),
            plain_para("Status", styles["table_hdr"]),
        ]
    ]
    for f in observed:
        bd = f.score_breakdown_json or {}
        stmt = bd.get("explicit_statement") or f.extracted_information
        if "|" in f.page_or_timestamp:
            loc_part, ts_part = [p.strip() for p in f.page_or_timestamp.split("|", 1)]
        else:
            loc_part, ts_part = f.page_or_timestamp, "Undated"
        ents_list = bd.get("machine_extracted_entities") or []
        ent_str = ", ".join(f"{e.get('entity_type')}: {e.get('value')}" for e in ents_list[:6]) or "None"
        obs_rows.append(
            [
                plain_para(f.id, styles["mono_cell"]),
                plain_para(f"{f.source_filename}\n({loc_part})", styles["table_cell"]),
                plain_para(ts_part, styles["table_cell"]),
                plain_para(clip_clean(stmt, 280), styles["table_cell"]),
                plain_para(ent_str, styles["table_cell"]),
                plain_para(f.review_status, styles["table_cell"]),
            ]
        )
    if len(obs_rows) == 1:
        obs_rows.append([plain_para("No Level 1 observations recorded.", styles["table_cell"]), "", "", "", "", ""])
    story.append(styled_table(obs_rows, [28.5, 30.0, 21.5, 48.0, 29.0, 21.0], styles))

    # =========================================================================
    # SECTION 4 — AI-ASSISTED CORRELATIONS AND HYPOTHESES (LEVELS 2 & 3)
    # =========================================================================
    story.extend(section_heading("4", LEGACY_OUTLINE[4], styles))
    story.append(
        callout_box(
            "ALGORITHMIC OVERLAP INTERPRETATION NOTICE",
            "Correlation scores (S = wE*E + wM*M + wT*T) measure semantic phrasing, shared identifier, and temporal proximity. "
            "They are NOT probabilities of factual truth or culpability. Repeated pairs from linked log files sharing a single "
            "IP/session do not constitute independent multi-source corroboration.",
            styles,
            kind="info",
        )
    )
    story.append(Spacer(1, 3 * mm))

    ecve_groups = [g for g in finding_groups if g.group_type == "ECVE_FINDING"]
    ecve_by_id = {f.id: f for f in ecve_findings}
    grouped_corr_ids: set[str] = set()
    if ecve_groups:
        story.append(sub_heading(f"4.1 Grouped Correlation Clusters ({len(ecve_groups)} cluster(s))", styles))
        for grp in ecve_groups:
            member_ids = list(grp.member_finding_ids_json or [])
            grouped_corr_ids.update(member_ids)
            members = [ecve_by_id[mid] for mid in member_ids if mid in ecve_by_id]
            scores = [float(m.algorithmic_score) for m in members if m.algorithmic_score is not None]
            score_range = (
                f"{min(scores):.2f} - {max(scores):.2f}" if scores and min(scores) != max(scores) else (f"{scores[0]:.2f}" if scores else "N/A")
            )
            refs_str = ", ".join(
                f"{sr.get('source_filename')} ({sr.get('location')})"
                for sr in (grp.supporting_records_json or [])[:8]
            )
            signals_set = sorted(
                {
                    sig
                    for m in members
                    for sig in ((m.score_breakdown_json or {}).get("active_signals") or [])
                }
            )
            detail_pairs = [
                ("Member Findings", f"{len(member_ids)} IDs: {', '.join(member_ids)}"),
                ("Overlap Score Range", score_range),
                ("Grouping Rationale", grp.dedup_reason),
                ("Summary & Signals", f"{grp.summary}" + (f" Active signals: {', '.join(signals_set)}." if signals_set else "")),
                ("Preserved Record Refs", refs_str or "See member findings"),
                ("Human Review Status", grp.review_status),
            ]
            story.append(
                finding_card(
                    f"[{grp.id}] {grp.title}",
                    f"S={score_range}",
                    resolve_semantic_key(grp.review_status),
                    detail_pairs,
                    styles,
                )
            )

    ungrouped_corr = [f for f in correlated if f.id not in grouped_corr_ids]
    story.append(
        sub_heading(
            f"4.2 Individual Unclustered Level 2 Correlations ({len(ungrouped_corr)} shown; {len(grouped_corr_ids)} shown in 4.1 clusters)",
            styles,
        )
    )
    if ungrouped_corr:
        corr_rows = [
            [
                plain_para("Finding ID", styles["table_hdr"]),
                plain_para("Sources & Locations", styles["table_hdr"]),
                plain_para("Score / Strength", styles["table_hdr"]),
                plain_para("Method, Matching Signals & Uncertainty", styles["table_hdr"]),
                plain_para("Review", styles["table_hdr"]),
            ]
        ]
        for f in ungrouped_corr:
            bd = f.score_breakdown_json or {}
            strength = bd.get("correlation_strength", "MODERATE")
            active_sigs = ", ".join(bd.get("active_signals") or []) or "sub-threshold proximity"
            supp_refs = "; ".join(f"{sr.get('source_filename')} ({sr.get('location')})" for sr in (f.supporting_records_json or []))
            score_txt = f"S={f.algorithmic_score:.2f}\n[{strength}]" if f.algorithmic_score is not None else strength
            corr_rows.append(
                [
                    plain_para(f.id, styles["mono_cell"]),
                    plain_para(f"{f.source_filename}\nRefs: {supp_refs or f.page_or_timestamp}", styles["table_cell"]),
                    plain_para(score_txt, styles["table_cell"]),
                    plain_para(
                        f"Method: {f.matching_methodology}\nSignals: {active_sigs}\nUncertainty: {f.uncertainty_indicator}",
                        styles["table_cell"],
                    ),
                    plain_para(f.review_status, styles["table_cell"]),
                ]
            )
        story.append(styled_table(corr_rows, [28.5, 40.0, 25.5, 63.0, 21.0], styles))
    else:
        story.append(plain_para("All Level 2 correlations are summarized inside grouped clusters above.", styles["meta"]))

    story.append(sub_heading(f"4.3 Level 3 Investigative Hypotheses ({len(hypotheses)} items)", styles))
    if hypotheses:
        for f in hypotheses:
            bd = f.score_breakdown_json or {}
            supp = ", ".join(bd.get("supporting_evidence") or [f.source_filename])
            counter = " ".join(bd.get("contradicting_or_alternative_evidence") or [])
            assumps = "; ".join(bd.get("unverified_assumptions") or [])
            story.append(
                finding_card(
                    f"[{f.id}] {f.title}",
                    f.review_status,
                    resolve_semantic_key(f.review_status),
                    [
                        ("Supporting Records", supp),
                        ("Methodology", f.matching_methodology),
                        ("Alternative / Counter Context", counter or clip_clean(f.extracted_information, 320)),
                        ("Unverified Assumptions", assumps or "Requires primary log/source verification."),
                        ("Uncertainty", f"{f.uncertainty_indicator} (No factual certainty or guilt probability assigned)"),
                    ],
                    styles,
                )
            )
    else:
        story.append(plain_para("No Level 3 investigative hypotheses generated.", styles["meta"]))

    # =========================================================================
    # SECTION 5 — CHRONOTRACE INCIDENT TIMELINE
    # =========================================================================
    story.extend(section_heading("5", LEGACY_OUTLINE[5], styles))
    story.append(
        plain_para(
            f"ChronoTrace distinguishes {len(dated_events)} timestamped incident event(s) from {len(undated_claims)} undated narrative claim(s). "
            + (
                f"Documentation file(s) ({', '.join(d.original_filename for d in doc_files)}) are excluded from incident event counts. "
                if doc_files
                else ""
            )
            + "Where source files omit an explicit timezone indicator, workspace-default UTC conversion is clearly tagged as assumed.",
            styles["body"],
        )
    )

    story.append(sub_heading(f"5.1 Timestamped Incident Sequence ({len(dated_events)} events)", styles))
    tl_rows = [
        [
            plain_para("Original Timestamp", styles["table_hdr"]),
            plain_para("Source Timezone", styles["table_hdr"]),
            plain_para("Normalized UTC", styles["table_hdr"]),
            plain_para("Validity", styles["table_hdr"]),
            plain_para("Source & Ref", styles["table_hdr"]),
            plain_para("Event Description", styles["table_hdr"]),
        ]
    ]
    for te in dated_events:
        val_lbl, _ = _timeline_validity_display(te)
        tl_rows.append(
            [
                plain_para(te.original_timestamp or "-", styles["mono_cell"]),
                plain_para(te.timezone_info or "UNKNOWN", styles["table_cell"]),
                plain_para(te.normalized_timestamp.strftime("%Y-%m-%d\n%H:%M UTC") if te.normalized_timestamp else "-", styles["mono_cell"]),
                plain_para(val_lbl, styles["table_cell"]),
                plain_para(f"{te.source_filename}\n({te.source_location})", styles["table_cell"]),
                plain_para(clip_clean(te.description, 220), styles["table_cell"]),
            ]
        )
    if len(tl_rows) == 1:
        tl_rows.append([plain_para("No timestamped incident events recorded.", styles["table_cell"]), "", "", "", "", ""])
    story.append(styled_table(tl_rows, [24.5, 22.0, 22.0, 22.5, 35.0, 52.0], styles))

    story.append(sub_heading(f"5.2 Undated Incident Claims & Contextual Observations ({len(undated_claims)} items)", styles))
    if undated_claims:
        und_rows = [
            [
                plain_para("Event ID", styles["table_hdr"]),
                plain_para("Source & Location", styles["table_hdr"]),
                plain_para("Category", styles["table_hdr"]),
                plain_para("Classification", styles["table_hdr"]),
                plain_para("Claim / Observation Text", styles["table_hdr"]),
            ]
        ]
        for te in undated_claims:
            und_rows.append(
                [
                    plain_para(te.id, styles["mono_cell"]),
                    plain_para(f"{te.source_filename}\n({te.source_location})", styles["table_cell"]),
                    plain_para((te.event_category or "").replace("_", " ").title(), styles["table_cell"]),
                    plain_para("UNDATED CLAIM\n(No timestamp invented)", styles["table_cell"]),
                    plain_para(clip_clean(te.description, 260), styles["table_cell"]),
                ]
            )
        story.append(styled_table(und_rows, [28.5, 34.0, 26.5, 29.0, 60.0], styles))
    else:
        story.append(plain_para("All eligible incident events carry explicit timestamps.", styles["meta"]))

    story.append(Spacer(1, 3 * mm))
    story.append(
        plain_para(
            f"Timeline Completeness Summary: {len(dated_events)} / {len(timeline_events)} eligible incident item(s) carry normalized timestamps "
            f"({ts_comp_pct}% timestamp completeness); {len(flagged_tl)} item(s) carry discrepancy flags.",
            styles["meta"],
        )
    )

    # =========================================================================
    # SECTION 6 — EVIDENCEX INCONSISTENCY ANALYSIS
    # =========================================================================
    story.extend(section_heading("6", LEGACY_OUTLINE[6], styles))
    story.append(
        plain_para(
            "Inconsistencies are grouped by review severity and discrepancy category. Each card pairs conflicting records side-by-side "
            "with non-accusatory analytical context.",
            styles["body"],
        )
    )
    if consistency_findings:
        for cf in consistency_findings:
            sev = (cf.severity or "MEDIUM").upper()
            pairs = [
                ("Category & Type", cf.inconsistency_type),
                ("Source A", f"{cf.record_a_source} ({cf.record_a_location}) -> {clip_clean(cf.record_a_summary, 200)}"),
            ]
            if cf.record_b_source:
                pairs.append(
                    ("Source B", f"{cf.record_b_source} ({cf.record_b_location or 'Record'}) -> {clip_clean(cf.record_b_summary or '', 200)}")
                )
            pairs.extend(
                [
                    ("Explanation", cf.explanation),
                    ("Human Review Status", f"{cf.review_status}" + (f" | Notes: {cf.reviewer_notes}" if cf.reviewer_notes else "")),
                ]
            )
            story.append(
                finding_card(
                    f"[{cf.id}] {cf.title}",
                    f"{sev} PRIORITY",
                    resolve_semantic_key(sev),
                    pairs,
                    styles,
                )
            )
    else:
        story.append(plain_para("No cross-source inconsistencies flagged in this analysis run.", styles["meta"]))

    # =========================================================================
    # SECTION 7 — HUMAN VERIFICATION AND AUDIT TRAIL
    # =========================================================================
    story.extend(section_heading("7", LEGACY_OUTLINE[7], styles))

    rev_summary_rows = [
        [
            plain_para("Artifact / Decision Scope", styles["table_hdr"]),
            plain_para("Total", styles["table_hdr"]),
            plain_para("Pending", styles["table_hdr"]),
            plain_para("Accepted", styles["table_hdr"]),
            plain_para("Rejected", styles["table_hdr"]),
            plain_para("Inconclusive", styles["table_hdr"]),
        ],
        [
            plain_para("ECVE Findings (L1 + L2 + L3)", styles["table_key"]),
            plain_para(str(len(ecve_findings)), styles["table_cell"]),
            plain_para(str(pending_ecve), styles["table_cell"]),
            plain_para(str(accepted_ecve), styles["table_cell"]),
            plain_para(str(rejected_ecve), styles["table_cell"]),
            plain_para(str(inconclusive_ecve), styles["table_cell"]),
        ],
        [
            plain_para("EvidenceX Alerts", styles["table_key"]),
            plain_para(str(len(consistency_findings)), styles["table_cell"]),
            plain_para(str(sum(1 for c in consistency_findings if c.review_status == "PENDING")), styles["table_cell"]),
            plain_para(str(sum(1 for c in consistency_findings if c.review_status == "ACCEPTED")), styles["table_cell"]),
            plain_para(str(sum(1 for c in consistency_findings if c.review_status == "REJECTED")), styles["table_cell"]),
            plain_para(str(sum(1 for c in consistency_findings if c.review_status == "INCONCLUSIVE")), styles["table_cell"]),
        ],
    ]
    story.append(styled_table(rev_summary_rows, [62.0, 20.0, 22.0, 23.0, 23.0, 28.0], styles))
    story.append(Spacer(1, 3 * mm))

    if not reviewed_ecve and not audit_logs:
        story.append(
            callout_box(
                "NO HUMAN REVIEW DECISIONS RECORDED",
                "Zero investigator review actions have been logged for this investigation. All extracted observations, correlations, "
                "inconsistency flags, and candidate entity links remain PENDING human verification.",
                styles,
                kind="warning",
            )
        )
    else:
        story.append(sub_heading(f"7.1 Recorded Investigator Review Actions ({len(audit_logs)} audit entries)", styles))
        if audit_logs:
            aud_rows = [
                [
                    plain_para("Timestamp (UTC)", styles["table_hdr"]),
                    plain_para("Target", styles["table_hdr"]),
                    plain_para("Decision Transition", styles["table_hdr"]),
                    plain_para("Reviewer", styles["table_hdr"]),
                    plain_para("Rationale / Notes", styles["table_hdr"]),
                ]
            ]
            for a in audit_logs:
                aud_rows.append(
                    [
                        plain_para(_fmt_utc(a.created_at), styles["mono_cell"]),
                        plain_para(f"{a.target_id}\n({a.target_type})", styles["table_cell"]),
                        plain_para(f"{a.previous_status} -> {a.new_status}", styles["table_cell"]),
                        plain_para(a.reviewer, styles["table_cell"]),
                        plain_para(a.notes or "—", styles["table_cell"]),
                    ]
                )
            story.append(styled_table(aud_rows, [32.0, 32.0, 32.0, 30.0, 52.0], styles))

    # =========================================================================
    # SECTION 8 — EVIDENCE GAP ANALYSIS
    # =========================================================================
    story.extend(section_heading("8", LEGACY_OUTLINE[8], styles))
    if evidence_gaps:
        cat_counts = Counter(g.gap_category for g in evidence_gaps)
        sev_counts = Counter((g.severity or "MEDIUM").upper() for g in evidence_gaps)
        story.append(
            plain_para(
                f"Detected {len(evidence_gaps)} evidence gap(s) across {len(cat_counts)} category/categories "
                f"(HIGH: {sev_counts.get('HIGH', 0)}, MEDIUM: {sev_counts.get('MEDIUM', 0)}, LOW: {sev_counts.get('LOW', 0)}).",
                styles["body"],
            )
        )
        gap_rows = [
            [
                plain_para("Gap ID", styles["table_hdr"]),
                plain_para("Category & Severity", styles["table_hdr"]),
                plain_para("Description & Related Sources", styles["table_hdr"]),
                plain_para("Expected Evidence", styles["table_hdr"]),
                plain_para("Status", styles["table_hdr"]),
            ]
        ]
        for gap in evidence_gaps:
            srcs = ", ".join(
                f"{sr.get('source_filename')} ({sr.get('location')})"
                for sr in (gap.supporting_sources_json or [])[:3]
            )
            gap_rows.append(
                [
                    plain_para(gap.id, styles["mono_cell"]),
                    plain_para(f"{(gap.gap_category or '').replace('_', ' ').title()}\n[{gap.severity}]", styles["table_cell"]),
                    plain_para(
                        f"{gap.title}\n{clip_clean(gap.description, 220)}" + (f"\nRelated: {srcs}" if srcs else ""),
                        styles["table_cell"],
                    ),
                    plain_para(gap.expected_evidence_type, styles["table_cell"]),
                    plain_para(gap.resolution_status, styles["table_cell"]),
                ]
            )
        story.append(styled_table(gap_rows, [28.5, 33.5, 62.0, 35.0, 19.0], styles))
    else:
        story.append(plain_para("No evidence gaps detected in the current analysis run.", styles["meta"]))

    # =========================================================================
    # SECTION 9 — ENTITY RESOLUTION
    # =========================================================================
    story.extend(section_heading("9", LEGACY_OUTLINE[9], styles))
    confirmed_er = [c for c in entity_candidates if c.verification_status == "CONFIRMED"]
    story.append(
        plain_para(
            f"Candidate identity links ({len(entity_candidates)} total; {len(confirmed_er)} confirmed) remain unmerged until "
            "explicitly verified by a human investigator. Similarity scores reflect lexical, identifier, and co-occurrence signals.",
            styles["body"],
        )
    )
    if entity_candidates:
        er_rows = [
            [
                plain_para("Candidate ID", styles["table_hdr"]),
                plain_para("Entity A", styles["table_hdr"]),
                plain_para("Entity B", styles["table_hdr"]),
                plain_para("Score", styles["table_hdr"]),
                plain_para("Matching Rationale & Source Refs", styles["table_hdr"]),
                plain_para("Status", styles["table_hdr"]),
            ]
        ]
        for cand in entity_candidates:
            attrs = "; ".join(cand.matching_attributes_json or [])
            refs = ", ".join(
                f"{sr.get('source_filename')} ({sr.get('location')})"
                for sr in (cand.source_records_json or [])[:4]
            )
            er_rows.append(
                [
                    plain_para(cand.id, styles["mono_cell"]),
                    plain_para(f"{cand.entity_a_value}\n({cand.entity_a_type})", styles["table_cell"]),
                    plain_para(f"{cand.entity_b_value}\n({cand.entity_b_type})", styles["table_cell"]),
                    plain_para(f"{cand.similarity_score:.2f}", styles["table_cell"]),
                    plain_para(f"{cand.matching_methodology}\n{attrs}\nRefs: {refs}", styles["table_cell"]),
                    plain_para(cand.verification_status, styles["table_cell"]),
                ]
            )
        story.append(styled_table(er_rows, [28.5, 27.5, 30.0, 14.0, 57.0, 21.0], styles))
    else:
        story.append(plain_para("No cross-source entity resolution candidates proposed.", styles["meta"]))

    # =========================================================================
    # SECTION 10 — INVESTIGATOR NARRATIVE SUMMARY
    # =========================================================================
    story.extend(section_heading("10", LEGACY_OUTLINE[10], styles))

    story.append(sub_heading("10.1 Executive Synthesis", styles))
    story.append(
        plain_para(
            f"Prepared from {len(incident_files)} incident evidence file(s) and {len(incident_records)} extracted record(s). "
            f"This narrative strictly separates source-cited facts ({len(observed)}) from cross-source correlations "
            f"({len(correlated)}), inconsistencies ({len(consistency_findings)}), and unresolved gaps ({len(open_gaps)} open).",
            styles["body_compact"],
        )
    )

    story.append(sub_heading("10.2 Observed Facts (Source-Cited)", styles))
    obs_narrative = [f for f in observed[:10]]
    if obs_narrative:
        for item in obs_narrative:
            bd = item.score_breakdown_json or {}
            stmt = clip_clean(bd.get("explicit_statement") or item.extracted_information, 220)
            story.append(
                plain_para(f"* [{item.source_filename} | {item.page_or_timestamp}] {stmt}", styles["body_compact"])
            )
    else:
        story.append(plain_para("No source-cited facts recorded.", styles["meta"]))

    story.append(sub_heading("10.3 Cross-Source Correlations", styles))
    if ecve_groups or ungrouped_corr:
        for grp in ecve_groups[:4]:
            story.append(
                plain_para(
                    f"* [{grp.id}] {grp.title} - {grp.dedup_reason} ({grp.review_status}).",
                    styles["body_compact"],
                )
            )
        for cf_item in ungrouped_corr[:5]:
            story.append(
                plain_para(
                    f"* [{cf_item.id} | S={cf_item.algorithmic_score or 0:.2f}] {cf_item.source_filename} ({cf_item.page_or_timestamp}) - {cf_item.matching_methodology}.",
                    styles["body_compact"],
                )
            )
    else:
        story.append(plain_para("No cross-source correlations identified.", styles["meta"]))

    story.append(sub_heading("10.4 Potential Inconsistencies", styles))
    for inc in consistency_findings[:8]:
        story.append(
            plain_para(
                f"* [{inc.id} | {inc.severity}] {inc.title} ({inc.record_a_source}"
                + (f" vs {inc.record_b_source}" if inc.record_b_source else "")
                + f") - {clip_clean(inc.explanation, 220)}",
                styles["body_compact"],
            )
        )
    if not consistency_findings:
        story.append(plain_para("No potential inconsistencies detected.", styles["meta"]))

    story.append(sub_heading("10.5 Unresolved Evidence Gaps", styles))
    for gap in open_gaps[:8]:
        story.append(
            plain_para(
                f"* [{gap.id} | {gap.severity}] {gap.title} (Expected: {gap.expected_evidence_type}).",
                styles["body_compact"],
            )
        )
    if not open_gaps:
        story.append(plain_para("No unresolved evidence gaps.", styles["meta"]))

    story.append(sub_heading("10.6 Investigative Limitations", styles))
    story.append(
        plain_para(
            "Statements in this narrative reflect machine-extracted excerpts and automated proximity checks only. "
            "Missing server-side mail/audit logs, unconfirmed IP geolocation endpoints, and omitted RFC-822 transport headers "
            "prevent causal conclusions without external verification.",
            styles["body_compact"],
        )
    )

    story.append(sub_heading("10.7 Recommended Verification Actions", styles))
    recs_actions = [
        "Verify email transport headers (Received, SPF/DKIM/DMARC) against upstream mail gateway logs before attributing phishing delivery.",
        "Corroborate external IPv4 logins against ISP/VPN/RADIUS session records (treating IP geolocation strictly as an indicator).",
        "Obtain granular mail-server audit logs for search and session events recorded in network telemetry.",
        "Review and confirm or reject pending ECVE findings and Entity Resolution links via the Human Verification Centre.",
    ]
    for act_txt in recs_actions:
        story.append(plain_para(f"* {act_txt}", styles["body_compact"]))

    if narrative and narrative.edited_summary and not narrative.edited_summary.lstrip().startswith("# Investigative Narrative Summary:"):
        story.append(sub_heading("10.8 Investigator-Authored Notes / Edits", styles))
        story.extend(markdown_blocks_to_flowables(narrative.edited_summary, styles))

    # =========================================================================
    # SECTION 11 — METHODOLOGY AND LIMITATIONS
    # =========================================================================
    story.extend(section_heading("11", LEGACY_OUTLINE[11], styles))

    emb_backend = telemetry.get("embedding_backend") or "Runtime TF-IDF / SentenceTransformer embedding fallback"
    nlp_backend = telemetry.get("nlp_backend") or "spaCy / deterministic forensic identifier extraction"
    rdy_method = _readiness_method_text(readiness)

    meth_pairs = [
        ("Hashing & Provenance", "SHA-256 computed on intake bytes; immutable originals isolated from working copies; append-only provenance logs."),
        ("File Parsing", "Working-copy extractors for PDF (PyMuPDF), EML (Python email.parser), DOCX (python-docx), CSV (csv.DictReader), TXT, and bounded ZIP containers."),
        ("Entity Extraction", f"Contextual forensic regex + NER ({nlp_backend}); excludes document headers and non-incident documentation files."),
        ("Correlation Methodology", f"Hybrid score S = wE*E + wM*M + wT*T ({emb_backend}); weights renormalized when timestamps are missing."),
        ("ChronoTrace", "Preserves raw timestamp strings, records explicit vs assumed timezone metadata, normalizes to UTC, and keeps undated claims separate."),
        ("EvidenceX & ECVE", "Structured cross-source comparison + 3-tier ECVE hierarchy separating Observed Facts, Correlated Findings, and Investigative Hypotheses."),
        ("Readiness Calculation", rdy_method),
    ]
    story.append(key_value_table(meth_pairs, styles, key_width_mm=44.0, val_width_mm=134.0))
    story.append(Spacer(1, 4 * mm))

    story.append(
        callout_box(
            "PROTOTYPE SCOPE & LEGAL LIMITATIONS",
            "TraceMind AI is a research/prototype investigative-assistance platform, NOT a certified digital forensics acquisition suite "
            "or legal chain-of-custody system. Correlation scores indicate lexical, identifier, or temporal overlap only and do not establish "
            "guilt, intent, or authenticity. Timestamp discrepancies may stem from clock drift, omitted timezones, or asynchronous logging.",
            styles,
            kind="warning",
        )
    )

    # =========================================================================
    # SECTION 12 — SOURCE REFERENCES AND APPENDIX
    # =========================================================================
    story.extend(section_heading("12", LEGACY_OUTLINE[12], styles))
    ref_rows = [
        [
            plain_para("Evidence ID", styles["table_hdr"]),
            plain_para("Role", styles["table_hdr"]),
            plain_para("Filename", styles["table_hdr"]),
            plain_para("Records", styles["table_hdr"]),
            plain_para("Index Span & Source SHA-256", styles["table_hdr"]),
        ]
    ]
    for ev in ordered_evidence:
        role = classify_evidence_role(ev)
        ev_recs = records_by_ev.get(ev.id, [])
        if ev_recs:
            span = f"{ev_recs[0].page_or_row} .. {ev_recs[-1].page_or_row}"
        else:
            span = "Container metadata only" if role == "ARCHIVE_CONTAINER" else "No parsed rows"
        ref_rows.append(
            [
                plain_para(ev.id, styles["mono_cell"]),
                plain_para(role_label_map.get(role, role), styles["table_cell"]),
                plain_para(ev.original_filename, styles["table_cell"]),
                plain_para(str(len(ev_recs)), styles["table_cell"]),
                plain_para(f"{span}\n{wrap_hash_tokens(ev.sha256_hash, 32)}", styles["mono_cell"]),
            ]
        )
    story.append(styled_table(ref_rows, [28.5, 28.5, 36.0, 20.0, 65.0], styles))
    story.append(Spacer(1, 4 * mm))

    story.append(sub_heading("12.1 Technical Definitions", styles))
    defs_pairs = [
        ("ECVE Level 1 (OBSERVED_FACT)", "Direct excerpt anchored to a specific Evidence ID and row/line/header index."),
        ("ECVE Level 2 (CORRELATED_FINDING)", "Algorithmic cross-source overlap link; strength reflects signal agreement (weak/moderate/strong)."),
        ("ECVE Level 3 (INVESTIGATIVE_HYPOTHESIS)", "Discrepancy or cluster prompt including alternative hypotheses and unverified assumptions."),
        ("Assumed Timezone UTC", "When a source omits timezone metadata, UTC conversion uses workspace default timezone and is explicitly flagged."),
        ("IP Geolocation Notice", "IP-to-city fields are unverified network indicators only; VPNs, NAT, or proxies may alter apparent origin."),
    ]
    story.append(key_value_table(defs_pairs, styles, key_width_mm=54.0, val_width_mm=124.0))

    doc.build(story, canvasmaker=make_numbered_canvas(investigation.id))

    report_details: Dict[str, Any] = {
        "filename": out_path.name,
        "incident_evidence_count": len(incident_files),
        "documentation_count": len(doc_files),
        "archive_container_count": len(archive_files),
        "evidence_count": len(incident_files),
        "gap_count": len(evidence_gaps),
    }
    if settings.is_durable_object_storage:
        from app.services.storage_service import build_object_key, store_object_bytes

        report_key = build_object_key("reports", investigation.id, out_path.name, owner_uid=investigation.owner_uid)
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


LEGACY_OUTLINE = [
    'Executive Summary',
    'Investigation Overview',
    'Evidence Inventory and Integrity',
    'Extracted Observations - ECVE Level 1',
    'AI-Assisted Correlations and Hypotheses',
    'ChronoTrace Incident Timeline',
    'EvidenceX Inconsistency Analysis',
    'Human Verification and Audit Trail',
    'Evidence Gap Analysis',
    'Entity Resolution',
    'Investigator Narrative Summary',
    'Methodology and Limitations',
    'Source References and Appendix',
]
