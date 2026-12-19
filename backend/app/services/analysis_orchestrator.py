"""Pipeline orchestrator executing TraceMind Core, ChronoTrace, EvidenceX, and ECVE."""

from datetime import datetime, timezone
from typing import Dict, List, Optional
from sqlalchemy.orm import Session

from app.services.performance import profile, timed
from app.config import settings
from app.database import db_write_lock
from app.models.entities import (
    AnalysisConfig,
    ConsistencyFinding,
    ECVEFinding,
    EvidenceFile,
    EvidenceRecord,
    ExtractedEntity,
    Investigation,
    TimelineEvent,
    UserProfile,
)
from app.services.consistency_service import analyze_consistency
from app.services.correlation_service import discover_cross_source_correlations
from app.services.deduplication_service import build_finding_groups
from app.services.entity_resolution_service import generate_entity_resolution_candidates
from app.services.entity_service import extract_entities_for_record
from app.services.evidence_classification import classify_evidence_role, split_evidence_population
from app.services.gap_detection_service import detect_evidence_gaps
from app.services.narrative_service import build_investigation_narrative
from app.services.provenance_service import log_provenance_event
from app.services.readiness_service import compute_readiness_assessment
from app.services.timeline_service import reconstruct_timeline
from app.services.verification_service import build_ecve_findings
from app.utils.security import generate_id


def get_effective_config(db: Session) -> AnalysisConfig:
    cfg = db.query(AnalysisConfig).filter(AnalysisConfig.id == 1).first()
    if cfg is None:
        from sqlalchemy.exc import IntegrityError

        cfg = AnalysisConfig(
            id=1,
            weight_semantic=settings.weight_semantic,
            weight_entity=settings.weight_entity,
            weight_temporal=settings.weight_temporal,
            correlation_threshold=settings.correlation_threshold,
            default_timezone="Asia/Kolkata",
            local_auth_enabled=False,
        )
        db.add(cfg)
        try:
            db.commit()
            db.refresh(cfg)
        except IntegrityError:
            # Concurrent serverless cold starts can race to create singleton config row id=1
            db.rollback()
            cfg = db.query(AnalysisConfig).filter(AnalysisConfig.id == 1).first()
    return cfg


def run_investigation_analysis(
    db: Session,
    investigation: Investigation,
    w_e: Optional[float] = None,
    w_m: Optional[float] = None,
    w_t: Optional[float] = None,
    threshold: Optional[float] = None,
) -> Dict:
    """Execute the complete AI processing pipeline on an investigation's working evidence."""
    with profile("analysis"), db_write_lock:
        return _run_investigation_analysis_impl(
            db=db,
            investigation=investigation,
            w_e=w_e,
            w_m=w_m,
            w_t=w_t,
            threshold=threshold,
        )


def filter_analyzable_evidence(evidence_files: List[EvidenceFile]) -> List[EvidenceFile]:
    """Exclude ZIP archive containers and documentation/reference files from incident analytics."""
    return [
        ev
        for ev in evidence_files
        if classify_evidence_role(ev) == "INCIDENT_EVIDENCE"
    ]


@timed("entity_extraction")
def _extract_entities(db, investigation, records):
    nlp_backend = "none"
    extracted_entity_rows = []
    for rec in records:
        ents, nlp_backend = extract_entities_for_record(
            rec.content, rec.structured_json, rec.page_or_row
        )
        rec.entities_json = ents
        for ent in ents:
            extracted_entity_rows.append(
                ExtractedEntity(
                    id=generate_id("ENT"),
                    investigation_id=investigation.id,
                    evidence_id=rec.evidence_id,
                    record_id=rec.id,
                    entity_type=ent["entity_type"],
                    value=ent["value"],
                    normalized_value=ent["normalized_value"],
                    page_or_row=ent["page_or_row"],
                    extraction_method=ent["extraction_method"],
                )
            )
    if extracted_entity_rows:
        db.bulk_save_objects(extracted_entity_rows)
    return extracted_entity_rows, nlp_backend


def _run_investigation_analysis_impl(
    db: Session,
    investigation: Investigation,
    w_e: Optional[float] = None,
    w_m: Optional[float] = None,
    w_t: Optional[float] = None,
    threshold: Optional[float] = None,
) -> Dict:
    cfg = get_effective_config(db)
    profile = db.query(UserProfile).filter(UserProfile.uid == investigation.owner_uid).first()
    eff_we = w_e if w_e is not None else (profile.weight_semantic if profile else cfg.weight_semantic)
    eff_wm = w_m if w_m is not None else (profile.weight_entity if profile else cfg.weight_entity)
    eff_wt = w_t if w_t is not None else (profile.weight_temporal if profile else cfg.weight_temporal)
    eff_thr = threshold if threshold is not None else (profile.correlation_threshold if profile else cfg.correlation_threshold)

    all_evidence_files = (
        db.query(EvidenceFile)
        .filter(EvidenceFile.investigation_id == investigation.id)
        .all()
    )
    population = split_evidence_population(all_evidence_files)
    evidence_files = population["incident_files"]
    incident_ids = population["incident_evidence_ids"]
    all_records = (
        db.query(EvidenceRecord)
        .filter(EvidenceRecord.investigation_id == investigation.id)
        .order_by(EvidenceRecord.evidence_id, EvidenceRecord.record_index)
        .all()
    )
    # Exclude non-incident documentation/container records from analytical engines while keeping files inspectable
    records = [r for r in all_records if r.evidence_id in incident_ids]
    for non_inc_rec in all_records:
        if non_inc_rec.evidence_id not in incident_ids:
            non_inc_rec.entities_json = []

    # Snapshot prior investigator review decisions before clearing derived tables so re-analysis preserves human work
    prior_tl_reviews = {
        (e.record_id, e.event_category): e.review_status
        for e in db.query(TimelineEvent).filter(TimelineEvent.investigation_id == investigation.id).all()
        if e.review_status != "PENDING"
    }
    prior_con_reviews = {
        (c.inconsistency_type, c.record_a_id, c.record_b_id or ""): (c.review_status, c.reviewer_notes)
        for c in db.query(ConsistencyFinding).filter(ConsistencyFinding.investigation_id == investigation.id).all()
        if c.review_status != "PENDING" or (c.reviewer_notes or "").strip()
    }
    def _ecve_review_key(f: ECVEFinding) -> tuple:
        rec_ids = tuple(sorted(str(sr.get("record_id", "")) for sr in (f.supporting_records_json or []) if sr.get("record_id")))
        return (f.ecve_level, f.source_record_id, f.page_or_timestamp, rec_ids, f.title)

    prior_ecve_reviews = {
        _ecve_review_key(f): (f.review_status, f.reviewer_notes, f.reviewed_at)
        for f in db.query(ECVEFinding).filter(ECVEFinding.investigation_id == investigation.id).all()
        if f.review_status != "PENDING" or (f.reviewer_notes or "").strip()
    }

    # Clear previously computed derived tables so re-analysis stays clean and consistent
    db.query(ExtractedEntity).filter(ExtractedEntity.investigation_id == investigation.id).delete()
    db.query(TimelineEvent).filter(TimelineEvent.investigation_id == investigation.id).delete()
    db.query(ConsistencyFinding).filter(ConsistencyFinding.investigation_id == investigation.id).delete()
    db.query(ECVEFinding).filter(ECVEFinding.investigation_id == investigation.id).delete()
    db.flush()

    # STEP 3: Entity Extraction
    extracted_entity_rows, nlp_backend = _extract_entities(db, investigation, records)

    # STEP 4 & 5: Embeddings (cached) + Cross-Source Correlation
    correlations, emb_backend = discover_cross_source_correlations(
        records,
        w_e=eff_we,
        w_m=eff_wm,
        w_t=eff_wt,
        threshold=eff_thr,
    )

    # STEP 6: ChronoTrace Timeline Reconstruction
    timeline_events = reconstruct_timeline(investigation.id, evidence_files, records)
    for evt in timeline_events:
        if (evt.record_id, evt.event_category) in prior_tl_reviews:
            evt.review_status = prior_tl_reviews[(evt.record_id, evt.event_category)]
        db.add(evt)

    # STEP 7: EvidenceX Consistency Analysis
    consistency_findings = analyze_consistency(
        investigation.id, evidence_files, records, timeline_events
    )
    for cf in consistency_findings:
        con_key = (cf.inconsistency_type, cf.record_a_id, cf.record_b_id or "")
        if con_key in prior_con_reviews:
            cf.review_status, cf.reviewer_notes = prior_con_reviews[con_key]
        db.add(cf)

    # STEP 8: ECVE Classification
    ecve_findings = build_ecve_findings(
        investigation.id,
        records,
        correlations,
        timeline_events,
        consistency_findings,
    )
    for fnd in ecve_findings:
        ecve_key = _ecve_review_key(fnd)
        if ecve_key in prior_ecve_reviews:
            fnd.review_status, fnd.reviewer_notes, fnd.reviewed_at = prior_ecve_reviews[ecve_key]
        db.add(fnd)
    db.flush()

    # STEP 9: Cross-Source Entity Resolution (Human confirmation required before merge)
    entity_candidates = generate_entity_resolution_candidates(
        db, investigation.id, records, extracted_entity_rows
    )

    # STEP 10: Reversible Finding Deduplication Groups
    finding_groups = build_finding_groups(
        db, investigation.id, ecve_findings, consistency_findings
    )

    # STEP 11: Reproducible 8-Category Evidence Gap Detection
    evidence_gaps = detect_evidence_gaps(
        db,
        investigation.id,
        evidence_files,
        records,
        extracted_entity_rows,
        timeline_events,
        consistency_findings,
        entity_candidates,
    )

    # STEP 12: Investigation Narrative Builder & Readiness Assessment
    build_investigation_narrative(
        db,
        investigation,
        evidence_files=evidence_files,
        records=records,
        entities=extracted_entity_rows,
        timeline_events=timeline_events,
        consistency_findings=consistency_findings,
        ecve_findings=ecve_findings,
        entity_candidates=entity_candidates,
        evidence_gaps=evidence_gaps,
    )
    readiness = compute_readiness_assessment(
        db,
        investigation.id,
        evidence_files=evidence_files,
        timeline_events=timeline_events,
        consistency_findings=consistency_findings,
        ecve_findings=ecve_findings,
        entity_candidates=entity_candidates,
        evidence_gaps=evidence_gaps,
    )

    # STEP 13: Application-level Provenance Event
    log_provenance_event(
        db,
        investigation_id=investigation.id,
        owner_uid=investigation.owner_uid,
        action_type="ANALYSIS_COMPLETED",
        title=(
            f"Completed AI pipeline: {len(extracted_entity_rows)} entities, "
            f"{len(entity_candidates)} ER candidates, {len(evidence_gaps)} gaps"
        ),
        integrity_status="N/A",
        actor="TraceMind Pipeline",
        details={
            "ecve_findings": len(ecve_findings),
            "entity_candidates": len(entity_candidates),
            "finding_groups": len(finding_groups),
            "evidence_gaps": len(evidence_gaps),
            "readiness": readiness.readiness_label,
            "readiness_score": readiness.readiness_score,
            "embedding_backend": emb_backend,
            "nlp_backend": nlp_backend,
            "archive_containers": population["archive_container_count"],
            "documentation_files": population["documentation_count"],
            "incident_evidence_files": population["incident_evidence_count"],
        },
    )

    now = datetime.now(timezone.utc)
    investigation.last_analyzed_at = now
    timed("commit")(db.commit)()

    return {
        "investigation_id": investigation.id,
        "evidence_files_processed": len(evidence_files),
        "records_analyzed": len(records),
        "entities_extracted": len(extracted_entity_rows),
        "timeline_events_created": len(timeline_events),
        "consistency_findings_created": len(consistency_findings),
        "ecve_findings_created": len(ecve_findings),
        "entity_candidates_created": len(entity_candidates),
        "finding_groups_created": len(finding_groups),
        "evidence_gaps_detected": len(evidence_gaps),
        "readiness_label": readiness.readiness_label,
        "embedding_backend": emb_backend,
        "nlp_backend": nlp_backend,
        "weights_used": {
            "semantic_E": eff_we,
            "entity_M": eff_wm,
            "temporal_T": eff_wt,
            "threshold": eff_thr,
        },
        "ran_at": now,
    }
