"""Pipeline orchestrator executing TraceMind Core, ChronoTrace, EvidenceX, and ECVE."""

from datetime import datetime, timezone
from collections import Counter
from typing import Any, Callable, Dict, List, Optional
from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.services.performance import profile, stage, timed
from app.config import settings
from app.database import db_write_lock
from app.models.entities import (
    AnalysisConfig,
    ConsistencyFinding,
    ECVEFinding,
    EntityResolutionCandidate,
    EvidenceFile,
    EvidenceGap,
    EvidenceRecord,
    ExtractedEntity,
    FindingGroup,
    Investigation,
    InvestigationNarrative,
    TimelineEvent,
    UserProfile,
)
from app.services.consistency_service import analyze_consistency
from app.services.correlation_service import discover_cross_source_correlations
from app.services.deduplication_service import build_finding_groups
from app.services.entity_resolution_service import generate_entity_resolution_candidates
from app.services.embedding_service import reuse_record_vectors
from app.services.ai_models import extract_nlp_signals
from app.services.entity_service import extract_entities_for_record, get_spacy_nlp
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
    auto_commit: bool = True,
    detached_inference: bool = False,
    progress_callback: Optional[Callable[[str], None]] = None,
) -> Dict:
    """Execute the complete AI processing pipeline on an investigation's working evidence."""
    with profile("analysis"), db_write_lock, reuse_record_vectors():
        revisions = {}
        if settings.image_ocr_enabled:
            revisions = {e.id: (e.metadata_json or {}).get("analysis_revision")
                         for e in db.query(EvidenceFile).filter_by(investigation_id=investigation.id)
                         if (e.metadata_json or {}).get("analysis_stale")}
        result = _run_investigation_analysis_impl(
            db=db,
            investigation=investigation,
            w_e=w_e,
            w_m=w_m,
            w_t=w_t,
            threshold=threshold,
            auto_commit=auto_commit,
            detached_inference=detached_inference,
            progress_callback=progress_callback,
        )
        if revisions:
            for ev in db.query(EvidenceFile).filter(EvidenceFile.id.in_(revisions)).populate_existing():
                meta = ev.metadata_json or {}
                if meta.get("analysis_revision") == revisions[ev.id]:
                    ev.metadata_json = {**meta, "analysis_stale": False}
            if auto_commit:
                db.commit()
        if settings.historical_case_linking_enabled:
            from app.models.entities import GuestWorkspace
            from app.services.historical_links import index_case
            if not db.get(GuestWorkspace, investigation.owner_uid):
                import logging
                try:
                    with db.begin_nested():
                        records = db.query(EvidenceRecord).filter_by(investigation_id=investigation.id).all()
                        index_case(db, investigation, records)
                    if auto_commit:
                        db.commit()
                except Exception:
                    logging.getLogger(__name__).exception("Historical indexing failed; use the backfill endpoint.")
        return result


def filter_analyzable_evidence(evidence_files: List[EvidenceFile]) -> List[EvidenceFile]:
    """Exclude ZIP archive containers and documentation/reference files from incident analytics."""
    return [
        ev
        for ev in evidence_files
        if classify_evidence_role(ev) == "INCIDENT_EVIDENCE"
    ]


@timed("entity_extraction")
def _extract_entities(investigation_id, records):
    nlp_backend = "none"
    extracted_entity_rows = []
    signals = {}
    nlp, _ = get_spacy_nlp()
    if nlp is not None and nlp.has_pipe("ner"):
        snippets = [(rec.content or "")[:4000] for rec in records]
        unique_snippets = list(dict.fromkeys(snippets))
        if len(unique_snippets) < len(snippets):
            doc_by_text = dict(zip(unique_snippets, nlp.pipe(unique_snippets, batch_size=64), strict=True))
            docs = (doc_by_text[s] for s in snippets)
        else:
            docs = nlp.pipe(snippets, batch_size=64)
    else:
        docs = (None for _ in records)
    for rec, doc in zip(records, docs, strict=True):
        # Signals historically inspect the first 3000 characters, NER the first 4000.
        signal_doc = doc if len(rec.content or "") <= 3000 else None
        signals[rec.id] = extract_nlp_signals(rec.content, doc=signal_doc)
        ents, nlp_backend = extract_entities_for_record(
            rec.content, rec.structured_json, rec.page_or_row, doc=doc
        )
        rec.entities_json = ents
        for ent in ents:
            extracted_entity_rows.append(
                ExtractedEntity(
                    id=generate_id("ENT"),
                    investigation_id=investigation_id,
                    evidence_id=rec.evidence_id,
                    record_id=rec.id,
                    entity_type=ent["entity_type"],
                    value=ent["value"],
                    normalized_value=ent["normalized_value"],
                    page_or_row=ent["page_or_row"],
                    extraction_method=ent["extraction_method"],
                )
            )
    return extracted_entity_rows, nlp_backend, signals


def _run_investigation_analysis_impl(
    db: Session,
    investigation: Investigation,
    w_e: Optional[float] = None,
    w_m: Optional[float] = None,
    w_t: Optional[float] = None,
    threshold: Optional[float] = None,
    auto_commit: bool = True,
    detached_inference: bool = False,
    progress_callback: Optional[Callable[[str], None]] = None,
) -> Dict:
    def _emit_stage(stage_name: str, *, detached_only: bool = False) -> None:
        if progress_callback is None:
            return
        if detached_only and db.get_bind().dialect.name == "sqlite" and db.in_transaction():
            return
        progress_callback(stage_name)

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
    ipdr_files = [ev for ev in evidence_files if (ev.metadata_json or {}).get("is_ipdr")]
    ocr_files = [ev for ev in evidence_files if settings.image_ocr_enabled and ev.file_format in {"JPEG", "PNG"}]
    if evidence_files and (all((ev.metadata_json or {}).get("is_ipdr") for ev in evidence_files)
                           or (ipdr_files and ocr_files and len(ipdr_files)+len(ocr_files) == len(evidence_files))):
        evidence_files = ipdr_files
        from app.services.ipdr_service import analyze_ipdr
        from app.models.entities import ReadinessAssessment

        _emit_stage("ANALYZING_IPDR")
        ipdr_records = (
            db.query(EvidenceRecord)
            .filter(EvidenceRecord.investigation_id == investigation.id,
                    EvidenceRecord.evidence_id.in_([ev.id for ev in evidence_files]))
            .order_by(EvidenceRecord.evidence_id, EvidenceRecord.record_index).all()
        )
        rejection_reasons = Counter()
        for ev in evidence_files:
            rejection_reasons.update((ev.metadata_json or {}).get("rejection_reasons", {}))
        quality = {"rows_read": sum((ev.metadata_json or {}).get("rows_read", 0) for ev in evidence_files),
                   "rows_accepted": sum((ev.metadata_json or {}).get("rows_accepted", 0) for ev in evidence_files),
                   "rows_rejected": sum((ev.metadata_json or {}).get("rows_rejected", 0) for ev in evidence_files),
                   "duplicates": sum((ev.metadata_json or {}).get("duplicates", 0) for ev in evidence_files),
                   "rejection_reasons": dict(rejection_reasons),
                   "date_start_ist": min((ev.metadata_json or {}).get("date_start_ist") for ev in evidence_files if (ev.metadata_json or {}).get("date_start_ist")) if any((ev.metadata_json or {}).get("date_start_ist") for ev in evidence_files) else None,
                   "date_end_ist": max((ev.metadata_json or {}).get("date_end_ist") for ev in evidence_files if (ev.metadata_json or {}).get("date_end_ist")) if any((ev.metadata_json or {}).get("date_end_ist") for ev in evidence_files) else None}
        result = analyze_ipdr(ipdr_records, quality)
        result["source_files"] = [{"id": ev.id, "filename": ev.original_filename} for ev in evidence_files]
        prior_ocr_reviews = {}
        if ocr_files:
            prior_ocr_reviews = {
                (f.source_record_id, f.title, f.ecve_level): (f.review_status, f.reviewer_notes, f.reviewed_at)
                for f in db.query(ECVEFinding).filter_by(investigation_id=investigation.id)
                if f.review_status != "PENDING" or f.reviewer_notes
            }
        for table in (ExtractedEntity, TimelineEvent, ConsistencyFinding, ECVEFinding,
                      EntityResolutionCandidate, EvidenceGap, FindingGroup, ReadinessAssessment):
            db.query(table).filter(table.investigation_id == investigation.id).delete()
        existing = db.query(InvestigationNarrative).filter_by(investigation_id=investigation.id).first()
        summary = (f"IPDR analysis: {result['totals']['sessions']:,} sessions across "
                   f"{result['totals']['subscribers']:,} subscribers. "
                   + (f"{len(result['leads'])} leads for review; highest priority: {result['leads'][0]['title']} "
                      f"(row {result['leads'][0]['source_rows'][0]})." if result['leads'] else "Nothing stands out under the configured thresholds."))
        if existing:
            existing.sections_json = {"ipdr_analysis": result, "generated_summary": summary}
            existing.edited_summary = summary
            existing.facts_vs_correlations_json = {}
        else:
            db.add(InvestigationNarrative(id=generate_id("NAR"), investigation_id=investigation.id,
                    sections_json={"ipdr_analysis": result, "generated_summary": summary},
                    edited_summary=summary, facts_vs_correlations_json={}))
        if ocr_files:
            ocr_records = db.query(EvidenceRecord).filter(
                EvidenceRecord.investigation_id == investigation.id,
                EvidenceRecord.evidence_id.in_([e.id for e in ocr_files])).all()
            # Bound the shared bridge independently of the specialist IPDR analysis.
            bridge = ipdr_records[:256]
            rows, _, _ = _extract_entities(investigation.id, ocr_records + bridge)
            db.add_all(rows)
            pairs, _ = discover_cross_source_correlations(
                ocr_records + bridge, w_e=eff_we, w_m=eff_wm, w_t=eff_wt, threshold=eff_thr)
            pairs = [p for p in pairs if any(p[k].evidence_id in {r.evidence_id for r in ocr_records}
                                             for k in ("record_a", "record_b"))]
            findings = build_ecve_findings(investigation.id, ocr_records, pairs, [], [])
            for finding in findings:
                previous = prior_ocr_reviews.get((finding.source_record_id, finding.title, finding.ecve_level))
                if previous:
                    finding.review_status, finding.reviewer_notes, finding.reviewed_at = previous
            db.add_all(findings)
            result["ocr_entities_extracted"] = len(rows)
            result["ocr_findings_created"] = len(findings)
            result["ocr_record_ids"] = [r.id for r in ocr_records]
        now = datetime.now(timezone.utc)
        investigation.last_analyzed_at = now
        if auto_commit:
            db.commit()
        return {"investigation_id": investigation.id, "evidence_files_processed": len(evidence_files),
                "records_analyzed": result["totals"]["sessions"], "entities_extracted": 0,
                "timeline_events_created": 0, "consistency_findings_created": 0,
                "ecve_findings_created": 0, "ipdr_leads_created": len(result["leads"]),
                "entity_candidates_created": 0,
                "finding_groups_created": 0, "evidence_gaps_detected": 0,
                "readiness_label": "IPDR completeness shown in report", "embedding_backend": "none",
                "nlp_backend": "none", "weights_used": {}, "ran_at": now,
                **({"ocr_entities_extracted": result["ocr_entities_extracted"],
                    "ocr_findings_created": result["ocr_findings_created"],
                    "ocr_record_ids": result["ocr_record_ids"]} if ocr_files else {})}
    all_records = (
        db.query(EvidenceRecord)
        .filter(EvidenceRecord.investigation_id == investigation.id)
        .order_by(EvidenceRecord.evidence_id, EvidenceRecord.record_index)
        .all()
    )
    # Exclude non-incident documentation/container records from analytical engines while keeping files inspectable
    records = [r for r in all_records if r.evidence_id in incident_ids]
    investigation_id = investigation.id

    # Fast deterministic structured-log pipeline (WI-01..WI-14): avoids O(N^2) embeddings & spaCy noise
    if records and any((ev.metadata_json or {}).get("is_structured_log") for ev in evidence_files):
        return _run_structured_log_analysis(
            db=db,
            investigation=investigation,
            evidence_files=evidence_files,
            records=records,
            population=population,
            eff_we=eff_we,
            eff_wm=eff_wm,
            eff_wt=eff_wt,
            eff_thr=eff_thr,
            auto_commit=auto_commit,
            emit_stage=_emit_stage,
        )

    if detached_inference:
        # Snapshot loaded records, release the read transaction during NLP and embedding inference.
        for record in all_records:
            db.expunge(record)
        db.commit()
    # STEP 3: Entity Extraction
    _emit_stage("EXTRACTING_ENTITIES", detached_only=True)
    extracted_entity_rows, nlp_backend, signals = _extract_entities(investigation_id, records)

    # STEP 4 & 5: Embeddings (cached) + Cross-Source Correlation
    _emit_stage("CORRELATING_EVIDENCE", detached_only=True)
    correlations, emb_backend = discover_cross_source_correlations(
        records,
        w_e=eff_we,
        w_m=eff_wm,
        w_t=eff_wt,
        threshold=eff_thr,
    )

    if detached_inference:
        db.add_all(all_records)
    for non_inc_rec in all_records:
        if non_inc_rec.evidence_id not in incident_ids:
            non_inc_rec.entities_json = []

    # Snapshot prior investigator review decisions before clearing derived tables so re-analysis preserves human work
    prior_tl_reviews = {
        (e.record_id, e.event_category): e.review_status
        for e in db.query(TimelineEvent.record_id, TimelineEvent.event_category, TimelineEvent.review_status)
        .filter(TimelineEvent.investigation_id == investigation.id, TimelineEvent.review_status != "PENDING")
    }
    prior_con_reviews = {
        (c.inconsistency_type, c.record_a_id, c.record_b_id or ""): (c.review_status, c.reviewer_notes)
        for c in db.query(ConsistencyFinding).filter(
            ConsistencyFinding.investigation_id == investigation.id,
            or_(ConsistencyFinding.review_status != "PENDING", ConsistencyFinding.reviewer_notes != ""),
        )
    }
    def _ecve_review_key(f: ECVEFinding) -> tuple:
        rec_ids = tuple(sorted(str(sr.get("record_id", "")) for sr in (f.supporting_records_json or []) if sr.get("record_id")))
        return (f.ecve_level, f.source_record_id, f.page_or_timestamp, rec_ids, f.title)

    prior_ecve_reviews = {
        _ecve_review_key(f): (f.review_status, f.reviewer_notes, f.reviewed_at)
        for f in db.query(ECVEFinding).filter(
            ECVEFinding.investigation_id == investigation.id,
            or_(ECVEFinding.review_status != "PENDING", ECVEFinding.reviewer_notes != ""),
        )
    }

    # Clear previously computed derived tables so re-analysis stays clean and consistent
    db.query(ExtractedEntity).filter(ExtractedEntity.investigation_id == investigation.id).delete()
    db.query(TimelineEvent).filter(TimelineEvent.investigation_id == investigation.id).delete()
    db.query(ConsistencyFinding).filter(ConsistencyFinding.investigation_id == investigation.id).delete()
    db.query(ECVEFinding).filter(ECVEFinding.investigation_id == investigation.id).delete()
    db.flush()

    if extracted_entity_rows:
        db.bulk_save_objects(extracted_entity_rows)

    # STEP 6: ChronoTrace Timeline Reconstruction
    _emit_stage("BUILDING_TIMELINE", detached_only=True)
    timeline_events = reconstruct_timeline(investigation.id, evidence_files, records, nlp_by_rec=signals)
    for evt in timeline_events:
        if (evt.record_id, evt.event_category) in prior_tl_reviews:
            evt.review_status = prior_tl_reviews[(evt.record_id, evt.event_category)]
    if timeline_events:
        db.add_all(timeline_events)

    # STEP 7: EvidenceX Consistency Analysis
    _emit_stage("ANALYZING_CONSISTENCY", detached_only=True)
    consistency_findings = analyze_consistency(
        investigation.id, evidence_files, records, timeline_events, nlp_by_rec=signals
    )
    for cf in consistency_findings:
        con_key = (cf.inconsistency_type, cf.record_a_id, cf.record_b_id or "")
        if con_key in prior_con_reviews:
            cf.review_status, cf.reviewer_notes = prior_con_reviews[con_key]
    if consistency_findings:
        db.add_all(consistency_findings)

    # STEP 8: ECVE Classification
    _emit_stage("CLASSIFYING_FINDINGS", detached_only=True)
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
    if ecve_findings:
        db.add_all(ecve_findings)

    # STEP 9: Cross-Source Entity Resolution (Human confirmation required before merge)
    _emit_stage("ENTITY_RESOLUTION", detached_only=True)
    entity_candidates = generate_entity_resolution_candidates(
        db, investigation.id, records, extracted_entity_rows
    )

    # STEP 10: Reversible Finding Deduplication Groups
    finding_groups = build_finding_groups(
        db, investigation.id, ecve_findings, consistency_findings
    )

    # STEP 11: Reproducible 8-Category Evidence Gap Detection
    _emit_stage("DETECTING_GAPS", detached_only=True)
    evidence_gaps = detect_evidence_gaps(
        db,
        investigation.id,
        evidence_files,
        records,
        extracted_entity_rows,
        timeline_events,
        consistency_findings,
        entity_candidates,
        nlp_by_rec=signals,
    )

    # STEP 12: Investigation Narrative Builder & Readiness Assessment
    _emit_stage("BUILDING_NARRATIVE", detached_only=True)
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
    _emit_stage("PERSISTING_RESULTS", detached_only=True)
    if auto_commit:
        with stage("commit"):
            db.commit()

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


def _as_utc_opt(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)


def _run_structured_log_analysis(
    *,
    db: Session,
    investigation: Investigation,
    evidence_files: List[EvidenceFile],
    records: List[EvidenceRecord],
    population: Dict[str, Any],
    eff_we: float,
    eff_wm: float,
    eff_wt: float,
    eff_thr: float,
    auto_commit: bool,
    emit_stage: Callable[..., None],
) -> Dict:
    """Execute deterministic structured-log pipeline (WI-01..WI-14) with zero O(N^2) embeddings."""
    import hashlib
    from app.services.structured_intel_service import run_structured_log_pipeline

    def det_id(prefix: str, key: str) -> str:
        return f"{prefix}-{hashlib.sha256(key.encode('utf-8')).hexdigest()[:10].upper()}"

    emit_stage("EXTRACTING_ENTITIES", detached_only=True)
    log_files = [e for e in evidence_files if (e.metadata_json or {}).get("is_structured_log")]
    log_ids = {e.id for e in log_files}
    documents = [e for e in evidence_files if e.id not in log_ids]
    docs = [r for r in records if r.evidence_id not in log_ids]
    records = [r for r in records if r.evidence_id in log_ids]
    primary_ev = log_files[0]
    ev_meta = primary_ev.metadata_json or {}
    header_metadata = dict(ev_meta.get("header_metadata") or {})
    if "server_cidrs" not in header_metadata and ev_meta.get("header_line_count"):
        from itertools import islice

        from app.services.structured_log_parser import extract_header_asset_metadata

        header = list(islice(
            (line for line in (primary_ev.extracted_text or "").splitlines() if line.strip()),
            ev_meta["header_line_count"],
        ))
        header_metadata["server_cidrs"] = extract_header_asset_metadata(header)["server_cidrs"]
    parsed_events: List[Dict[str, Any]] = []
    rec_by_ev_key: Dict[tuple, EvidenceRecord] = {}
    extracted_entity_rows: List[ExtractedEntity] = []
    entity_seen: set = set()

    from collections import Counter
    def original_id(rec):
        data = rec.structured_json or {}
        return data.get("event_id") or data.get("log_event_id") or ""

    counts = Counter(original_id(r) for r in records if not (r.structured_json or {}).get("is_duplicate"))
    for rec in records:
        sj = rec.structured_json or {}
        dt_utc = _as_utc_opt(rec.timestamp_normalized)
        ev_dict = {
            "line_no": int(sj.get("line") or rec.record_index + 1),
            "raw_line": rec.content,
            "content_hash": sj.get("content_hash", ""),
            "ts_raw": rec.timestamp_raw or "",
            "ts_utc": dt_utc,
            "ts_offset_raw": rec.timezone_detected or "",
            "ts_has_offset": bool(sj.get("ts_has_offset", True)),
            "ts_assumed_tz": bool(sj.get("ts_assumed_tz", False)),
            "ts_tz_reason": sj.get("ts_tz_reason", ""),
            "ts_tz_confidence": sj.get("ts_tz_confidence", "EXPLICIT"),
            "event_id": (original_id(rec) if original_id(rec) and counts[original_id(rec)] == 1 else f"{original_id(rec)}@{rec.id}"),
            "source": sj.get("source") or "",
            "type": sj.get("type") or "",
            "severity": sj.get("severity") or "",
            "message": sj.get("message") or "",
            "fields": dict(sj.get("fields") or {}),
            "aliases": dict(sj.get("aliases") or {}),
            "quality_flags": list(sj.get("quality_flags") or []),
            "is_duplicate": bool(sj.get("is_duplicate", False)),
            "duplicate_of_line": sj.get("duplicate_of_line"),
            "collision_with_lines": list(sj.get("collision_with_lines") or []),
            "evidence_id": rec.evidence_id,
            "record_id": rec.id,
            "source_filename": rec.source_filename,
        }
        parsed_events.append(ev_dict)
        if ev_dict["event_id"] and not ev_dict["is_duplicate"]:
            rec_by_ev_key[(ev_dict["event_id"], ev_dict["source"], ev_dict["type"])] = rec
            rec_by_ev_key.setdefault((ev_dict["event_id"], "", ""), rec)

        if not ev_dict["is_duplicate"]:
            ents, _ = extract_entities_for_record(rec.content, sj, rec.page_or_row)
            rec.entities_json = ents
            for ent in ents:
                ekey = (rec.id, ent["entity_type"], ent["normalized_value"])
                if ekey in entity_seen:
                    continue
                entity_seen.add(ekey)
                extracted_entity_rows.append(
                    ExtractedEntity(
                        id=det_id("ENT", f"{investigation.id}|{ekey}"),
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

    parsed_log = {
        "header_metadata": header_metadata,
        "total_event_lines": sum((e.metadata_json or {}).get("total_event_lines", 0) for e in evidence_files) or len(parsed_events),
        "distinct_event_count": sum(1 for e in parsed_events if not e["is_duplicate"]),
        "distinct_event_id_count": len(counts) - int("" in counts),
        "duplicate_count": sum(1 for e in parsed_events if e["is_duplicate"]),
        "dominant_offsets_by_source": ev_meta.get("dominant_offsets_by_source") or {},
        "file_dominant_offset": ev_meta.get("file_dominant_offset") or "+00:00",
        "quality_findings": [dict(qf, evidence_id=e.id) for e in log_files for qf in ((e.metadata_json or {}).get("quality_findings") or [])],
        "audit_decisions": [ad for e in evidence_files for ad in ((e.metadata_json or {}).get("audit_decisions") or [])],
        "events": parsed_events,
        "confirmed_schema_mappings": {
            item.id: (item.metadata_json or {}).get("confirmed_schema_mapping") for item in log_files
        },
    }

    emit_stage("CORRELATING_EVIDENCE", detached_only=True)
    sa = run_structured_log_pipeline(parsed_log)

    scoped_ids = {}
    for category in ("findings", "correlations", "hypotheses"):
        for item in sa[category]:
            old_id = item["id"]
            item["id"] = scoped_ids[old_id] = det_id(old_id.split("-")[0], investigation.id + "|" + old_id)
            for alt in item.get("alternative_explanations", []):
                alt["finding_id"] = scoped_ids[alt["finding_id"]]
            for group in item.get("independent_groups", []):
                group["finding_ids"] = [scoped_ids[key] for key in group["finding_ids"]]

    # Snapshot existing human review decisions before clearing derived tables
    prior_tl_reviews = {
        (e.record_id, e.event_category): e.review_status
        for e in db.query(TimelineEvent.record_id, TimelineEvent.event_category, TimelineEvent.review_status)
        .filter(TimelineEvent.investigation_id == investigation.id, TimelineEvent.review_status != "PENDING")
    }
    prior_con_reviews = {
        (c.inconsistency_type, c.record_a_id, c.title): (c.review_status, c.reviewer_notes)
        for c in db.query(ConsistencyFinding).filter(
            ConsistencyFinding.investigation_id == investigation.id,
            or_(ConsistencyFinding.review_status != "PENDING", ConsistencyFinding.reviewer_notes != ""),
        )
    }
    prior_ecve_reviews = {
        (f.ecve_level, f.title, f.source_record_id): (f.review_status, f.reviewer_notes, f.reviewed_at)
        for f in db.query(ECVEFinding).filter(
            ECVEFinding.investigation_id == investigation.id,
            or_(ECVEFinding.review_status != "PENDING", ECVEFinding.reviewer_notes != ""),
        )
    }
    prior_er_reviews = {
        c.candidate_key: (c.verification_status, c.reviewer_notes, c.reviewed_at)
        for c in db.query(EntityResolutionCandidate).filter(
            EntityResolutionCandidate.investigation_id == investigation.id,
            EntityResolutionCandidate.verification_status.in_(["CONFIRMED", "REJECTED"]),
        )
    }
    prior_gap_reviews = {
        g.gap_fingerprint: (g.resolution_status, g.reviewer_notes, g.reviewed_at)
        for g in db.query(EvidenceGap).filter(
            EvidenceGap.investigation_id == investigation.id,
            EvidenceGap.resolution_status != "NEW",
        )
    }

    db.query(ExtractedEntity).filter(ExtractedEntity.investigation_id == investigation.id).delete()
    db.query(TimelineEvent).filter(TimelineEvent.investigation_id == investigation.id).delete()
    db.query(ConsistencyFinding).filter(ConsistencyFinding.investigation_id == investigation.id).delete()
    db.query(ECVEFinding).filter(ECVEFinding.investigation_id == investigation.id).delete()
    db.query(EntityResolutionCandidate).filter(EntityResolutionCandidate.investigation_id == investigation.id).delete()
    db.query(FindingGroup).filter(FindingGroup.investigation_id == investigation.id).delete()
    db.query(EvidenceGap).filter(EvidenceGap.investigation_id == investigation.id).delete()
    db.flush()

    if extracted_entity_rows:
        db.bulk_save_objects(extracted_entity_rows)

    # Timeline events (deduplicated; corrected UTC stored alongside raw original_timestamp)
    emit_stage("BUILDING_TIMELINE", detached_only=True)
    distinct_events = [e for e in parsed_events if not e["is_duplicate"]]
    distinct_events.sort(key=lambda e: (0 if e["ts_corrected_utc"] else 1, e["ts_corrected_utc"].timestamp() if e["ts_corrected_utc"] else float("inf"), e["line_no"]))

    def _cat_for_source(src: str, typ: str) -> str:
        if src in {"IDP", "VPN"} or typ in {"AUTH_SUCCESS", "AUTH_FAILURE", "MFA_PUSH", "PASSWORD_OK"}:
            return "AUTHENTICATION"
        if src in {"Mail-GW", "Mail-Audit"}:
            return "COMMUNICATION"
        if src == "ERP" and typ in {"PAYMENT_APPROVE", "PAYMENT_RELEASE", "VENDOR_BANK_CHANGE", "VENDOR_BANK_CHANGE_APPROVE"}:
            return "TRANSACTION"
        return "SYSTEM_LOG"

    timeline_events: List[TimelineEvent] = []
    for ev in distinct_events:
        status_lbl = "MISSING_TIMESTAMP" if ev["ts_corrected_utc"] is None else (
            "DISCREPANCY_FLAGGED" if (ev["skew_status"] == "UNVERIFIED_CLOCK" or ev["late_ingest"]
                                      or ev.get("ordering_anomaly")) else
            "CORRECTED" if ev["skew_status"] == "VERIFIED_CORRECTED" else "VALID"
        )
        notes = []
        if ev["ts_assumed_tz"]:
            notes.append(f"ASSUMED_TZ ({ev['ts_tz_reason']})")
        if ev["skew_status"] == "VERIFIED_CORRECTED":
            link = f"SK-{ev['source']}-{ev['aliases']['host'] if ev['source'] == 'EDR' else 'all'}"
            sa.setdefault("corrections", {})[ev["record_id"]] = {
                "correction_s": ev["skew_applied_seconds"], "skew_finding_id": link}
            notes.append(f"Clock correction {ev['skew_applied_seconds']:+.0f}s (raw={ev['ts_raw']})")
        elif ev["skew_status"] == "UNVERIFIED_CLOCK":
            notes.append("UNVERIFIED_CLOCK")
        if ev["late_ingest"]:
            notes.append("LATE_INGEST batch")
        cat = _cat_for_source(ev["source"], ev["type"])
        te = TimelineEvent(
            id=det_id("EVT", f"{investigation.id}|{ev['record_id']}|{ev['line_no']}"),
            investigation_id=investigation.id,
            evidence_id=ev["evidence_id"],
            record_id=ev["record_id"],
            source_filename=ev["source_filename"][:255],
            source_location=f"Line {ev['line_no']}",
            description=ev["raw_line"][:500],
            event_category=cat,
            original_timestamp=ev["ts_raw"][:128] if ev["ts_raw"] else None,
            normalized_timestamp=ev["ts_corrected_utc"],
            timezone_info=(
                f"ASSUMED_TZ ({ev['ts_tz_reason']})" if ev["ts_assumed_tz"] else (ev["ts_offset_raw"] or "UNKNOWN")
            )[:64],
            timestamp_status=status_lbl,
            discrepancy_note="; ".join(notes) if notes else None,
            uncertainty_note=("; ".join(notes) or "Parsed with explicit UTC offset.")[:255],
            confidence_indicator=0.92 if ev["ts_has_offset"] else 0.72,
            review_status=prior_tl_reviews.get((ev["record_id"], cat), "PENDING"),
        )
        timeline_events.append(te)
    if timeline_events:
        db.bulk_save_objects(timeline_events)

    # EvidenceX Consistency alerts: ALL WI-02 quality defects + WI-04 clock/late-ingest/ordering findings
    emit_stage("ANALYZING_CONSISTENCY", detached_only=True)
    consistency_findings: List[ConsistencyFinding] = []
    def _find_rec(eid: str) -> Optional[EvidenceRecord]:
        return rec_by_ev_key.get((eid, "", ""))

    def _add_cf(inc_type: str, title: str, expl: str, sev: str, unc: str, ra: EvidenceRecord, method: str, rb: Optional[EvidenceRecord] = None) -> None:
        p_stat, p_notes = prior_con_reviews.get((inc_type, ra.id, title[:255]), ("PENDING", ""))
        consistency_findings.append(
            ConsistencyFinding(
                id=det_id("CON", f"{investigation.id}|{inc_type}|{ra.id}|{title}"),
                investigation_id=investigation.id,
                inconsistency_type=inc_type[:64],
                title=title[:255],
                explanation=expl,
                severity=sev[:16],
                uncertainty_indicator=unc[:128],
                record_a_id=ra.id,
                record_a_evidence_id=ra.evidence_id,
                record_a_source=ra.source_filename[:255],
                record_a_location=ra.page_or_row[:64],
                record_a_summary=ra.content[:400],
                record_b_id=rb.id if rb else None,
                record_b_evidence_id=rb.evidence_id if rb else None,
                record_b_source=rb.source_filename[:255] if rb else None,
                record_b_location=rb.page_or_row[:64] if rb else None,
                record_b_summary=rb.content[:400] if rb else None,
                matching_methodology=method[:255],
                review_status=p_stat,
                reviewer_notes=p_notes,
            )
        )

    by_line = {(e["evidence_id"], e["line_no"]): rec for e, rec in zip(parsed_events, records)}
    for qf in sa["quality_findings"]:
        ra = by_line.get((qf["evidence_id"], qf.get("line_no")))
        if ra is None:
            continue
        _add_cf(
            qf["kind"],
            f"Data quality ({qf['kind']}): {qf.get('event_id', '')} at line {qf.get('line_no', '')}",
            qf["description"],
            qf.get("severity", "LOW"),
            "LOW_UNCERTAINTY (deterministic parser check)",
            ra,
            "Structured log parser data-quality audit (WI-02)",
        )
    for sf in sa["clock_analysis"]["skew_findings"]:
        ra = _find_rec(sf["event_ids"][0] if sf.get("event_ids") else "")
        if ra is None:
            continue
        _add_cf(
            "TIMESTAMP_MISMATCH",
            f"{sf['kind']}: {sf['source']}" + (f" ({sf['host']})" if sf.get("host") else ""),
            sf["description"],
            sf.get("severity", "MEDIUM"),
            f"{sf.get('confidence', 'LOW')}_CONFIDENCE (anchor delta statistics)",
            ra,
            sf.get("basis", "Cross-source clock-skew estimator (WI-04)"),
        )
    for li in sa["clock_analysis"]["late_ingest_findings"]:
        ra = _find_rec(li["event_ids"][0] if li.get("event_ids") else "")
        if ra is None:
            continue
        _add_cf(
            "LATE_INGEST",
            f"Late-ingested batch: {li['source']} / {li['host']} ({li['count']} events)",
            li["description"],
            li.get("severity", "MEDIUM"),
            "LOW_UNCERTAINTY (ingestion-order monotonicity check)",
            ra,
            "Ingestion-order vs event-time comparison (WI-04)",
        )
    sa["ordering_checks"] = {}
    for oa in sa["clock_analysis"]["ordering_anomalies"]:
        ra = _find_rec(oa["cause_event_id"])
        if ra is None:
            continue
        rb = _find_rec(oa["effect_event_id"])
        _add_cf(
            "TIMESTAMP_MISMATCH",
            f"{oa['status']}: ordering check  {oa['effect_event_id']} before {oa['cause_event_id']}",
            oa["description"],
            oa["severity"],
            "LOW_UNCERTAINTY (causal ordering check)",
            ra,
            "Cross-source causal pair check (WI-04)",
            rb=rb,
        )
        sa["ordering_checks"][consistency_findings[-1].id] = {
            "resolution_status": oa["status"], "skew_finding_id": oa.get("skew_finding_id")}
    if consistency_findings:
        db.add_all(consistency_findings)

    # ECVE Levels 1, 2, 3 (deterministic rule findings, structured correlations, incident chain hypotheses)
    emit_stage("CLASSIFYING_FINDINGS", detached_only=True)
    ecve_findings: List[ECVEFinding] = []
    def citations(item):
        refs = []
        for eid in dict.fromkeys(item["event_ids"]):
            rec = rec_by_ev_key.get((eid, "", ""))
            if rec:
                refs.append(dict(record_id=rec.id, evidence_id=rec.evidence_id,
                                 source_filename=rec.source_filename, event_id=original_id(rec),
                                 location=f"Line {(rec.structured_json or {}).get('line') or rec.record_index+1}",
                                 timestamp=rec.timestamp_raw, excerpt=rec.content[:300]))
        return refs

    for f in sa["findings"]:
        ra = _find_rec(f["event_ids"][0] if f["event_ids"] else "")
        if ra is None:
            continue
        p_stat, p_notes, p_rev = prior_ecve_reviews.get(("OBSERVED_FACT", f["title"][:255], ra.id), ("PENDING", "", None))
        ecve_findings.append(
            ECVEFinding(
                id=f["id"],
                investigation_id=investigation.id,
                ecve_level="OBSERVED_FACT",
                title=f["title"][:255],
                extracted_information=f["rationale"],
                evidence_ids_json=sorted({ref["evidence_id"] for ref in citations(f)}),
                source_filename=ra.source_filename[:255],
                source_record_id=ra.id,
                page_or_timestamp=f"{f['rule']} | {f['stage_hint']} | {f['event_count']} evt(s)"[:128],
                matching_methodology=(f"Deterministic rule {f['rule']}" +
                                      (f" ({f['mitre_attack']})" if f["mitre_attack"] not in ("", "—", "-") else ""))[:255],
                supporting_records_json=citations(f)[:12],
                algorithmic_score=1.0 if f["confidence"] == "HIGH" else (0.7 if f["confidence"] == "MEDIUM" else 0.4),
                score_breakdown_json={
                    "rule": f["rule"],
                    "stage_hint": f["stage_hint"],
                    "label": f["label"],
                    "mitre_attack": f["mitre_attack"],
                    "confidence": f["confidence"],
                    "severity": f["severity"],
                    "event_ids": f["event_ids"],
                    "thresholds_hit": f["thresholds_hit"],
                    "benign_alternatives": f["benign_alternatives"],
                    "needs_human_review": f["label"] != "explained",
                    "explained_by": f.get("explained_by"),
                    "matched_attributes": f.get("matched_attributes", []),
                },
                uncertainty_indicator="LOW_UNCERTAINTY" if f["confidence"] == "HIGH" else "MODERATE_UNCERTAINTY",
                review_status=p_stat,
                reviewer_notes=p_notes,
                reviewed_at=p_rev,
            )
        )
    for c in sa["correlations"]:
        ra = _find_rec(c["event_ids"][0] if c["event_ids"] else "")
        if ra is None:
            continue
        p_stat, p_notes, p_rev = prior_ecve_reviews.get(("CORRELATED_FINDING", c["title"][:255], ra.id), ("PENDING", "", None))
        ecve_findings.append(
            ECVEFinding(
                id=c["id"],
                investigation_id=investigation.id,
                ecve_level="CORRELATED_FINDING",
                title=c["title"][:255],
                extracted_information=c["explanation"],
                evidence_ids_json=sorted({ref["evidence_id"] for ref in citations(c)}),
                source_filename=", ".join(c["sources"])[:255],
                source_record_id=ra.id,
                page_or_timestamp=c["phase"][:128],
                matching_methodology=("Structured join on " + ", ".join(c["join_keys"]) if c["join_keys"] else "Unverified cross-source sequence")[:255],
                supporting_records_json=citations(c)[:12],
                algorithmic_score=c["score"],
                score_breakdown_json=c["score_breakdown"],
                uncertainty_indicator=c["uncertainty"],
                review_status=p_stat,
                reviewer_notes=p_notes,
                reviewed_at=p_rev,
            )
        )
    for h in sa["hypotheses"]:
        ra = _find_rec(h["event_ids"][0] if h["event_ids"] else "")
        if ra is None:
            continue
        p_stat, p_notes, p_rev = prior_ecve_reviews.get(("INVESTIGATIVE_HYPOTHESIS", h["title"][:255], ra.id), ("PENDING", "", None))
        ecve_findings.append(
            ECVEFinding(
                id=h["id"],
                investigation_id=investigation.id,
                ecve_level="INVESTIGATIVE_HYPOTHESIS",
                title=h["title"][:255],
                extracted_information=h["explanation"],
                evidence_ids_json=sorted({ref["evidence_id"] for ref in citations(h)}),
                source_filename="Multiple sources",
                source_record_id=ra.id,
                page_or_timestamp=f"{h['stage_count']} stages"[:128],
                matching_methodology="Deterministic kill-chain entity linking (WI-10)",
                supporting_records_json=citations(h)[:12],
                algorithmic_score=None,
                score_breakdown_json={
                    "confidence": h["confidence"],
                    "hypothesis_type": h["hypothesis_type"],
                    "stages_covered": h["stages_covered"],
                    "entities": h["entities"],
                    "alternative_explanations": h["alternative_explanations"],
                    "unverified_assumptions": h["unverified_assumptions"],
                    "recommended_actions": h["recommended_actions"],
                    "guilt_probability_assigned": False,
                },
                uncertainty_indicator="REQUIRES_CORROBORATION",
                review_status=p_stat,
                reviewer_notes=p_notes,
                reviewed_at=p_rev,
            )
        )
    if ecve_findings:
        db.add_all(ecve_findings)

    # Entity resolution candidates (WI-12)
    emit_stage("ENTITY_RESOLUTION", detached_only=True)
    entity_candidates: List[EntityResolutionCandidate] = []
    for c in sa["entity_candidates"]:
        p_stat, p_notes, p_rev = prior_er_reviews.get(c["candidate_key"], ("PENDING", "", None))
        entity_candidates.append(
            EntityResolutionCandidate(
                id=det_id("ERC", f"{investigation.id}|{c['candidate_key']}"),
                investigation_id=investigation.id,
                candidate_key=c["candidate_key"][:255],
                entity_a_value=c["entity_a_value"][:255],
                entity_a_type=c["entity_a_type"][:64],
                entity_a_norm=c["entity_a_norm"][:255],
                entity_b_value=c["entity_b_value"][:255],
                entity_b_type=c["entity_b_type"][:64],
                entity_b_norm=c["entity_b_norm"][:255],
                source_records_json=c.get("source_records", []),
                matching_attributes_json=c.get("matching_attributes", []),
                matching_methodology=c["matching_methodology"][:255],
                similarity_score=c["similarity_score"],
                uncertainty=c["uncertainty"][:64],
                verification_status=p_stat,
                reviewer_notes=p_notes,
                reviewed_at=p_rev,
            )
        )

    # Actionable evidence gaps (WI-11)
    emit_stage("DETECTING_GAPS", detached_only=True)
    evidence_gaps = structured_gap_rows(investigation.id, sa["gaps"], prior_gap_reviews)

    emb_backend = "structured-key-joins (no-embeddings)"
    nlp_backend = "structured_log_schema"
    if docs:
        rows, nlp_backend, signals = _extract_entities(investigation.id, docs)
        db.add_all(rows)
        extracted_entity_rows.extend(rows)
        keys = {e.normalized_value for e in rows}
        bridge = [r for r in records if any(e["normalized_value"] in keys for e in r.entities_json or [])]
        pairs, emb_backend = discover_cross_source_correlations(
            docs + bridge, eff_we, eff_wm, eff_wt, eff_thr)
        pairs = [pair for pair in pairs if any(pair[k].evidence_id not in log_ids
                                              for k in ("record_a", "record_b"))]
        events = reconstruct_timeline(investigation.id, documents, docs, nlp_by_rec=signals)
        for event in events:
            event.review_status = prior_tl_reviews.get((event.record_id, event.event_category), "PENDING")
        checks = analyze_consistency(investigation.id, documents, docs, events, nlp_by_rec=signals)
        for check in checks:
            check.review_status, check.reviewer_notes = prior_con_reviews.get(
                (check.inconsistency_type, check.record_a_id, check.title), ("PENDING", ""))
        findings = build_ecve_findings(investigation.id, docs, pairs, events, checks)
        for finding in findings:
            finding.review_status, finding.reviewer_notes, finding.reviewed_at = prior_ecve_reviews.get(
                (finding.ecve_level, finding.title, finding.source_record_id), ("PENDING", "", None))
        db.add_all(events + checks + findings)
        timeline_events.extend(events)
        consistency_findings.extend(checks)
        ecve_findings.extend(findings)
        linked_ids = {r.id for r in bridge}
        candidates = generate_entity_resolution_candidates(
            db, investigation.id, docs + bridge,
            rows + [e for e in extracted_entity_rows if e.record_id in linked_ids])
        for candidate in candidates:
            if candidate.candidate_key in prior_er_reviews:
                candidate.verification_status, candidate.reviewer_notes, candidate.reviewed_at = (
                    prior_er_reviews[candidate.candidate_key])
        doc_gaps = detect_evidence_gaps(db, investigation.id, documents, docs, rows, events,
                                       checks, candidates, nlp_by_rec=signals)
        for gap in doc_gaps:
            if gap.gap_fingerprint in prior_gap_reviews:
                gap.resolution_status, gap.reviewer_notes, gap.reviewed_at = prior_gap_reviews[gap.gap_fingerprint]
        generated_keys = {c.candidate_key for c in candidates}
        fingerprints = {g.gap_fingerprint for g in doc_gaps}
        entity_candidates = [c for c in entity_candidates if c.candidate_key not in generated_keys]
        evidence_gaps = [g for g in evidence_gaps if g.gap_fingerprint not in fingerprints]
        entity_candidates.extend(candidates)
        evidence_gaps.extend(doc_gaps)
    db.add_all(entity_candidates + evidence_gaps)

    # Narrative & Readiness (WI-13/WI-14)
    emit_stage("BUILDING_NARRATIVE", detached_only=True)
    primary_hyp = sa["hypotheses"][0] if sa["hypotheses"] else {}
    summary_lines = [
        f"# Investigative Narrative Summary: {investigation.title} ({investigation.id})",
        "",
        primary_hyp.get("explanation", "Structured-log analysis completed."),
        "",
        "## Recommended Verification Actions",
    ]
    for act in primary_hyp.get("recommended_actions", []):
        summary_lines.append(f"- {act}")
    if docs:
        summary_lines.append("## Document and cross-source findings")
        summary_lines.extend(f"- {f.title}" for f in findings if f.ecve_level != "OBSERVED_FACT")
    ordered = sorted((f for f in sa["findings"] if f["label"] == "malicious"),
                     key=lambda f: f["time_start"] or "")
    summary_lines.append(f"## Timeline of {len(ordered)} findings (UTC)")
    for f in ordered:
        summary_lines.append(f"- {f['time_start']} {f['stage_hint']} | {f['title']} [{f['event_ids'][0]}]")
    generated_prose = "\n".join(summary_lines)

    existing_nar = db.query(InvestigationNarrative).filter(InvestigationNarrative.investigation_id == investigation.id).first()
    now = datetime.now(timezone.utc)
    sections_payload = {
        "structured_analysis": sa,
        "has_documents": bool(docs),
        "generated_summary": generated_prose,
        "key_cited_records": [citations(f)[0] for f in ordered if f["severity"] == "HIGH" and citations(f)],
        "entities": [],
        "communications": [],
        "transactions": [],
        "system_activities": [],
        "event_totals": {category: sum(te.event_category == category for te in timeline_events)
                         for category in sorted({te.event_category for te in timeline_events})},
        "chronological_relationships": [f["stage_hint"] for f in ordered],
        "stages": list(dict.fromkeys(f["stage_hint"] for f in ordered)),
        "inconsistencies": [c.title for c in consistency_findings],
        "missing_information": [g.title for g in evidence_gaps],
        "unresolved_questions": [{"id": gap.id, "type": gap.severity, "question": gap.title}
                                 for gap in evidence_gaps if gap.resolution_status in {"NEW", "UNDER_REVIEW", "INCONCLUSIVE"}],
    }
    facts_payload = {
        "observed_facts": [{"id": f["id"], "title": f["title"], "label": f["label"],
                            "source": f["rule"], "statement": f["title"]} for f in sa["findings"]],
        "algorithmic_correlations": [{"id": c["id"], "title": c["title"], "score": c["score"]} for c in sa["correlations"]],
        "investigative_hypotheses": [{"id": h["id"], "title": h["title"]} for h in sa["hypotheses"]],
        "unresolved_gaps": [{"title": g["title"], "severity": g["severity"]} for g in sa["gaps"]],
    }
    if existing_nar:
        existing_nar.sections_json = sections_payload
        existing_nar.facts_vs_correlations_json = facts_payload
        if not (existing_nar.edited_summary or "").strip():
            existing_nar.edited_summary = generated_prose
        existing_nar.generated_at = now
        existing_nar.updated_at = now
    else:
        db.add(
            InvestigationNarrative(
                id=det_id("NAR", investigation.id),
                investigation_id=investigation.id,
                sections_json=sections_payload,
                facts_vs_correlations_json=facts_payload,
                edited_summary=generated_prose,
                reviewer_notes="",
                generated_at=now,
                updated_at=now,
            )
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
        structured_inputs=None if docs else sa["readiness_inputs"],
    )

    log_provenance_event(
        db,
        investigation_id=investigation.id,
        owner_uid=investigation.owner_uid,
        action_type="ANALYSIS_COMPLETED",
        title=(
            f"Completed structured-log pipeline: {sa['distinct_event_count']} distinct events, "
            f"{len(ecve_findings)} ECVE findings, {len(evidence_gaps)} gaps"
        ),
        integrity_status="N/A",
        actor="TraceMind Structured Pipeline",
        details={
            "structured_log": True,
            "ecve_findings": len(ecve_findings),
            "entity_candidates": len(entity_candidates),
            "evidence_gaps": len(evidence_gaps),
            "readiness": readiness.readiness_label,
            "readiness_score": readiness.readiness_score,
            "normalization_decisions": sa["audit_decisions"],
            "archive_containers": population["archive_container_count"],
            "documentation_files": population["documentation_count"],
            "incident_evidence_files": population["incident_evidence_count"],
        },
    )
    investigation.last_analyzed_at = now
    emit_stage("PERSISTING_RESULTS", detached_only=True)
    if auto_commit:
        with stage("commit"):
            db.commit()

    return {
        "investigation_id": investigation.id,
        "evidence_files_processed": len(evidence_files),
        "records_analyzed": sa["distinct_event_count"] + len(docs),
        "entities_extracted": len(extracted_entity_rows),
        "timeline_events_created": len(timeline_events),
        "consistency_findings_created": len(consistency_findings),
        "ecve_findings_created": len(ecve_findings),
        "entity_candidates_created": len(entity_candidates),
        "finding_groups_created": 0,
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


def structured_gap_rows(investigation_id, gaps, prior_gap_reviews):
    def det_id(prefix, key):
        import hashlib
        return f"{prefix}-{hashlib.sha256(key.encode()).hexdigest()[:10].upper()}"

    evidence_gaps: List[EvidenceGap] = []
    seen_ids = set()
    for g in gaps:
        gap_id = det_id("GAP", f"{investigation_id}|{g['fingerprint']}")
        if gap_id in seen_ids:
            continue
        seen_ids.add(gap_id)
        p_stat, p_notes, p_rev = prior_gap_reviews.get(g["fingerprint"], ("NEW", "", None))
        evidence_gaps.append(
            EvidenceGap(
                id=gap_id,
                investigation_id=investigation_id,
                gap_fingerprint=g["fingerprint"],
                gap_category=g["gap_category"],
                title=g["title"][:255],
                description=g["description"],
                severity=g["severity"],
                expected_evidence_type=g["expected_evidence_type"][:128],
                related_entities_json=g["related_entities"],
                related_record_ids_json=g["related_event_ids"],
                supporting_sources_json=[],
                detection_method=g["detection_method"][:255],
                confidence_indicator=g["confidence_indicator"],
                uncertainty_note=g["uncertainty_note"][:255],
                resolution_status=p_stat,
                reviewer_notes=p_notes,
                reviewed_at=p_rev,
            )
        )

    return evidence_gaps
