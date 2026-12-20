"""Advanced Investigative Intelligence API routes.

Exposes:
- Evidence Gap Detection & Review (/api/gaps/...)
- Intelligent Entity Resolution (/api/entity-resolution/...)
- Evidence Provenance & Hash Re-verification (/api/provenance/...)
- Investigation Narrative Builder (/api/narrative/...)
- Investigation Readiness Assessment (/api/readiness/...)
- Natural Language Investigation Search (/api/search/.../nl)
- Finding Deduplication Groups (/api/verification/.../groups)
"""

from datetime import datetime, timezone
from typing import List, Optional
from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from app.auth.local_workspace import WorkspaceUser, get_current_user
from app.api.verification import _resolve_reviewer_identity
from app.auth.ownership import ensure_vercel_demo_if_empty, get_owned_evidence, get_owned_investigation
from app.database import db_write_lock, get_db
from app.models.entities import (
    ConsistencyFinding,
    ECVEFinding,
    EntityResolutionCandidate,
    EvidenceFile,
    EvidenceGap,
    EvidenceProvenanceEvent,
    EvidenceRecord,
    ExtractedEntity,
    FindingGroup,
    GapResolutionHistory,
    InvestigationNarrative,
    ReadinessAssessment,
    TimelineEvent,
)
from app.schemas.schemas import (
    EntityResolutionCandidateResponse,
    EntityResolutionReviewRequest,
    EvidenceGapOverviewResponse,
    EvidenceGapResponse,
    EvidenceGapReviewRequest,
    EvidenceProvenanceEventResponse,
    FindingGroupResponse,
    GapResolutionHistoryResponse,
    InvestigationNarrativeResponse,
    NLSearchResponse,
    NarrativeUpdateRequest,
    ProvenanceOverviewResponse,
    ReadinessAssessmentResponse,
)
from app.services.activity_service import record_activity
from app.services.analysis_orchestrator import filter_analyzable_evidence
from app.services.gap_detection_service import detect_evidence_gaps, review_evidence_gap
from app.services.integrity_service import verify_evidence_integrity
from app.services.interactive_guard import (
    acquire_interactive_ml_slot,
    compute_cache_key,
    compute_investigation_data_version,
    get_cached_result,
    invalidate_investigation_cache,
    set_cached_result,
)
from app.services.narrative_service import build_investigation_narrative
from app.services.nl_search_service import execute_natural_language_search
from app.services.provenance_service import (
    PROVENANCE_DISCLAIMER,
    backfill_missing_provenance,
    log_provenance_event,
    reverify_evidence_and_log,
)
from app.services.quota_service import (
    check_guest_feature_enabled,
    guard_evidence_mutation,
    workspace_operation,
)
from app.services.readiness_service import compute_readiness_assessment

router = APIRouter(prefix="/api", tags=["Advanced Intelligence"])


def _recompute_readiness_for_inv(db: Session, investigation_id: str) -> ReadinessAssessment:
    analyzable_files = filter_analyzable_evidence(
        db.query(EvidenceFile).filter(EvidenceFile.investigation_id == investigation_id).all()
    )
    narrative = (
        db.query(InvestigationNarrative)
        .filter(InvestigationNarrative.investigation_id == investigation_id)
        .first()
    )
    sa = (narrative.sections_json or {}).get("structured_analysis") if narrative and isinstance(narrative.sections_json, dict) else None
    structured_inputs = sa.get("readiness_inputs") if isinstance(sa, dict) else None
    return compute_readiness_assessment(
        db,
        investigation_id,
        evidence_files=analyzable_files,
        timeline_events=db.query(TimelineEvent).filter(TimelineEvent.investigation_id == investigation_id).all(),
        consistency_findings=db.query(ConsistencyFinding).filter(ConsistencyFinding.investigation_id == investigation_id).all(),
        ecve_findings=db.query(ECVEFinding).filter(ECVEFinding.investigation_id == investigation_id).all(),
        entity_candidates=db.query(EntityResolutionCandidate).filter(EntityResolutionCandidate.investigation_id == investigation_id).all(),
        evidence_gaps=db.query(EvidenceGap).filter(EvidenceGap.investigation_id == investigation_id).all(),
        structured_inputs=structured_inputs,
    )


# --- 1. Evidence Gap Detection ---

@router.get("/gaps/{investigation_id}", response_model=EvidenceGapOverviewResponse)
def get_evidence_gaps(
    investigation_id: str,
    category: Optional[str] = Query(default=None),
    resolution_status: Optional[str] = Query(default=None),
    db: Session = Depends(get_db),
    current_user: WorkspaceUser = Depends(get_current_user),
):
    get_owned_investigation(db, investigation_id, current_user.uid)

    all_gaps = (
        db.query(EvidenceGap)
        .filter(EvidenceGap.investigation_id == investigation_id)
        .order_by(EvidenceGap.created_at.desc())
        .all()
    )
    # Auto-run initial gap detection on legacy analyzed investigations only ONCE per data version
    narrative = db.query(InvestigationNarrative).filter_by(investigation_id=investigation_id).first() if not all_gaps else None
    if not all_gaps and not (narrative and (narrative.sections_json or {}).get("structured_analysis")):
        ev_files = filter_analyzable_evidence(
            db.query(EvidenceFile).filter(EvidenceFile.investigation_id == investigation_id).all()
        )
        recs = db.query(EvidenceRecord).filter(EvidenceRecord.investigation_id == investigation_id).all()
        if ev_files and recs:
            data_version = compute_investigation_data_version(db, investigation_id)
            marker_key = compute_cache_key("gaps_checked", {"inv": investigation_id})
            already_checked = get_cached_result(
                db,
                owner_uid=current_user.uid,
                investigation_id=investigation_id,
                cache_key=marker_key,
                data_version=data_version,
            )
            if already_checked is None:
                with acquire_interactive_ml_slot(db, raise_on_busy=False) as acquired:
                    if acquired:
                        all_gaps = detect_evidence_gaps(
                            db,
                            investigation_id,
                            ev_files,
                            recs,
                            db.query(ExtractedEntity).filter(ExtractedEntity.investigation_id == investigation_id).all(),
                            db.query(TimelineEvent).filter(TimelineEvent.investigation_id == investigation_id).all(),
                            db.query(ConsistencyFinding).filter(ConsistencyFinding.investigation_id == investigation_id).all(),
                            db.query(EntityResolutionCandidate).filter(EntityResolutionCandidate.investigation_id == investigation_id).all(),
                        )
                        db.commit()
                        new_version = compute_investigation_data_version(db, investigation_id)
                        set_cached_result(
                            db,
                            owner_uid=current_user.uid,
                            investigation_id=investigation_id,
                            cache_key=marker_key,
                            data_version=new_version,
                            payload={"checked": True, "count": len(all_gaps)},
                        )

    by_category = {}
    by_status = {}
    filtered = []
    for g in all_gaps:
        by_category[g.gap_category] = by_category.get(g.gap_category, 0) + 1
        by_status[g.resolution_status] = by_status.get(g.resolution_status, 0) + 1
        if category and g.gap_category != category.upper():
            continue
        if resolution_status and g.resolution_status != resolution_status.upper():
            continue
        filtered.append(g)

    history = (
        db.query(GapResolutionHistory)
        .filter(GapResolutionHistory.investigation_id == investigation_id)
        .order_by(GapResolutionHistory.created_at.desc())
        .limit(50)
        .all()
    )

    return EvidenceGapOverviewResponse(
        investigation_id=investigation_id,
        total_gaps=len(filtered),
        by_category=by_category,
        by_status=by_status,
        gaps=[EvidenceGapResponse.model_validate(g) for g in filtered],
        history=[GapResolutionHistoryResponse.model_validate(h) for h in history],
    )


@router.post("/gaps/{investigation_id}/refresh", response_model=EvidenceGapOverviewResponse)
def refresh_evidence_gaps(
    investigation_id: str,
    db: Session = Depends(get_db),
    current_user: WorkspaceUser = Depends(get_current_user),
):
    get_owned_investigation(db, investigation_id, current_user.uid)
    check_guest_feature_enabled(current_user, "ml")
    with workspace_operation(db, current_user, "REFRESH_GAPS", investigation_id):
        guard_evidence_mutation(db, current_user, investigation_id)
        with acquire_interactive_ml_slot(db, raise_on_busy=True):
            narrative = db.query(InvestigationNarrative).filter_by(investigation_id=investigation_id).first()
            sa = (narrative.sections_json or {}).get("structured_analysis") if narrative else None
            if sa:
                from app.services.analysis_orchestrator import structured_gap_rows
                from app.services.structured_intel_service import rebuild_structured_gaps
                rebuilt = rebuild_structured_gaps(sa)
                current = db.query(EvidenceGap).filter_by(investigation_id=investigation_id).all()
                existing = {g.gap_fingerprint for g in current}
                expected = {g["fingerprint"] for g in rebuilt}
                if not narrative.sections_json.get("has_documents"):
                    for row in current:
                        if row.gap_fingerprint not in expected and row.resolution_status == "NEW":
                            db.delete(row)
                db.add_all([g for g in structured_gap_rows(investigation_id, rebuilt, {})
                            if g.gap_fingerprint not in existing])
                db.flush()
            else:
                detect_evidence_gaps(
                    db,
                    investigation_id,
                    filter_analyzable_evidence(db.query(EvidenceFile).filter(EvidenceFile.investigation_id == investigation_id).all()),
                    db.query(EvidenceRecord).filter(EvidenceRecord.investigation_id == investigation_id).all(),
                    db.query(ExtractedEntity).filter(ExtractedEntity.investigation_id == investigation_id).all(),
                    db.query(TimelineEvent).filter(TimelineEvent.investigation_id == investigation_id).all(),
                    db.query(ConsistencyFinding).filter(ConsistencyFinding.investigation_id == investigation_id).all(),
                    db.query(EntityResolutionCandidate).filter(EntityResolutionCandidate.investigation_id == investigation_id).all(),
                )
            _recompute_readiness_for_inv(db, investigation_id)
            invalidate_investigation_cache(db, investigation_id)
            db.commit()
    return get_evidence_gaps(investigation_id, None, None, db, current_user)


@router.post("/gaps/{gap_id}/review", response_model=EvidenceGapResponse)
def review_gap_item(
    gap_id: str,
    payload: EvidenceGapReviewRequest,
    db: Session = Depends(get_db),
    current_user: WorkspaceUser = Depends(get_current_user),
):
    gap = db.query(EvidenceGap).filter(EvidenceGap.id == gap_id).first()
    if not gap:
        ensure_vercel_demo_if_empty(db, current_user.uid)
        gap = db.query(EvidenceGap).filter(EvidenceGap.id == gap_id).first()
    if not gap:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Evidence gap not found.")
    get_owned_investigation(db, gap.investigation_id, current_user.uid)

    reviewer_identity = _resolve_reviewer_identity(payload.reviewer, current_user)
    updated, _ = review_evidence_gap(
        db,
        gap,
        new_status=payload.resolution_status,
        notes=payload.reviewer_notes,
        reviewer=reviewer_identity,
    )
    _recompute_readiness_for_inv(db, gap.investigation_id)
    log_provenance_event(
        db,
        investigation_id=gap.investigation_id,
        action_type="GAP_REVIEWED",
        title=f"Marked evidence gap {gap.id} as {payload.resolution_status}",
        actor=reviewer_identity,
        details={"gap_id": gap.id, "status": payload.resolution_status, "notes": payload.reviewer_notes},
    )
    db.commit()
    record_activity(
        db,
        owner_uid=current_user.uid,
        event_type="GAP_REVIEWED",
        title=f"Gap {gap.id} marked {payload.resolution_status}",
        actor_email=current_user.email,
        investigation_id=gap.investigation_id,
        target_id=gap.id,
        notify_level="success",
        notify_message=f"Evidence gap '{gap.title}' updated to {payload.resolution_status}.",
    )
    return EvidenceGapResponse.model_validate(updated)


# --- 2. Intelligent Entity Resolution ---

@router.get("/entity-resolution/{investigation_id}", response_model=List[EntityResolutionCandidateResponse])
def list_entity_resolution_candidates(
    investigation_id: str,
    verification_status: Optional[str] = Query(default=None),
    db: Session = Depends(get_db),
    current_user: WorkspaceUser = Depends(get_current_user),
):
    get_owned_investigation(db, investigation_id, current_user.uid)
    query = db.query(EntityResolutionCandidate).filter(
        EntityResolutionCandidate.investigation_id == investigation_id
    )
    if verification_status:
        query = query.filter(EntityResolutionCandidate.verification_status == verification_status.upper())
    items = query.order_by(EntityResolutionCandidate.similarity_score.desc()).all()
    return [EntityResolutionCandidateResponse.model_validate(c) for c in items]


@router.post("/entity-resolution/{candidate_id}/review", response_model=EntityResolutionCandidateResponse)
def review_entity_resolution_candidate(
    candidate_id: str,
    payload: EntityResolutionReviewRequest,
    db: Session = Depends(get_db),
    current_user: WorkspaceUser = Depends(get_current_user),
):
    cand = db.query(EntityResolutionCandidate).filter(EntityResolutionCandidate.id == candidate_id).first()
    if not cand:
        ensure_vercel_demo_if_empty(db, current_user.uid)
        cand = db.query(EntityResolutionCandidate).filter(EntityResolutionCandidate.id == candidate_id).first()
    if not cand:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Entity candidate not found.")
    get_owned_investigation(db, cand.investigation_id, current_user.uid)

    reviewer_identity = _resolve_reviewer_identity(payload.reviewer, current_user)
    cand.verification_status = payload.verification_status
    cand.reviewer_notes = payload.reviewer_notes
    cand.reviewed_at = datetime.now(timezone.utc)
    log_provenance_event(
        db,
        investigation_id=cand.investigation_id,
        action_type="ENTITY_RESOLUTION_REVIEWED",
        title=(
            f"Entity link '{cand.entity_a_value}' <-> '{cand.entity_b_value}' marked "
            f"{payload.verification_status}"
        ),
        actor=reviewer_identity,
        details={"candidate_id": cand.id, "status": payload.verification_status},
    )
    _recompute_readiness_for_inv(db, cand.investigation_id)
    db.commit()
    db.refresh(cand)
    return EntityResolutionCandidateResponse.model_validate(cand)


# --- 3. Evidence Provenance & History ---

@router.get("/provenance/{investigation_id}", response_model=ProvenanceOverviewResponse)
def get_investigation_provenance(
    investigation_id: str,
    evidence_id: Optional[str] = Query(default=None),
    db: Session = Depends(get_db),
    current_user: WorkspaceUser = Depends(get_current_user),
):
    get_owned_investigation(db, investigation_id, current_user.uid)
    ev_files = db.query(EvidenceFile).filter(EvidenceFile.investigation_id == investigation_id).all()
    backfill_missing_provenance(db, investigation_id, ev_files)

    q = db.query(EvidenceProvenanceEvent).filter(EvidenceProvenanceEvent.investigation_id == investigation_id)
    if evidence_id:
        q = q.filter(EvidenceProvenanceEvent.evidence_id == evidence_id)
    events = q.order_by(EvidenceProvenanceEvent.created_at.desc()).limit(200).all()

    integrity_summary = [verify_evidence_integrity(ev) for ev in ev_files]
    return ProvenanceOverviewResponse(
        investigation_id=investigation_id,
        disclaimer=PROVENANCE_DISCLAIMER,
        events=[EvidenceProvenanceEventResponse.model_validate(e) for e in events],
        integrity_summary=integrity_summary,
    )


@router.post("/provenance/{evidence_id}/reverify")
def reverify_evidence_hash(
    evidence_id: str,
    db: Session = Depends(get_db),
    current_user: WorkspaceUser = Depends(get_current_user),
):
    ev = get_owned_evidence(db, evidence_id, current_user.uid)
    result = reverify_evidence_and_log(db, ev, actor=_resolve_reviewer_identity(None, current_user))
    return result


# --- 4. Narrative Builder ---

@router.get("/narrative/{investigation_id}", response_model=InvestigationNarrativeResponse)
def get_investigation_narrative(
    investigation_id: str,
    db: Session = Depends(get_db),
    current_user: WorkspaceUser = Depends(get_current_user),
):
    inv = get_owned_investigation(db, investigation_id, current_user.uid)
    narrative = (
        db.query(InvestigationNarrative)
        .filter(InvestigationNarrative.investigation_id == investigation_id)
        .first()
    )
    if not narrative:
        with workspace_operation(db, current_user, "BUILD_NARRATIVE", investigation_id):
            with acquire_interactive_ml_slot(db, raise_on_busy=True):
                narrative = build_investigation_narrative(
                    db,
                    inv,
                    evidence_files=filter_analyzable_evidence(
                        db.query(EvidenceFile).filter(EvidenceFile.investigation_id == investigation_id).all()
                    ),
                    records=db.query(EvidenceRecord).filter(EvidenceRecord.investigation_id == investigation_id).all(),
                    entities=db.query(ExtractedEntity).filter(ExtractedEntity.investigation_id == investigation_id).all(),
                    timeline_events=db.query(TimelineEvent).filter(TimelineEvent.investigation_id == investigation_id).all(),
                    consistency_findings=db.query(ConsistencyFinding).filter(ConsistencyFinding.investigation_id == investigation_id).all(),
                    ecve_findings=db.query(ECVEFinding).filter(ECVEFinding.investigation_id == investigation_id).all(),
                    entity_candidates=db.query(EntityResolutionCandidate).filter(EntityResolutionCandidate.investigation_id == investigation_id).all(),
                    evidence_gaps=db.query(EvidenceGap).filter(EvidenceGap.investigation_id == investigation_id).all(),
                )
                db.commit()
                db.refresh(narrative)
    return InvestigationNarrativeResponse.model_validate(narrative)


@router.put("/narrative/{investigation_id}", response_model=InvestigationNarrativeResponse)
def update_investigation_narrative(
    investigation_id: str,
    payload: NarrativeUpdateRequest,
    db: Session = Depends(get_db),
    current_user: WorkspaceUser = Depends(get_current_user),
):
    inv = get_owned_investigation(db, investigation_id, current_user.uid)
    narrative = (
        db.query(InvestigationNarrative)
        .filter(InvestigationNarrative.investigation_id == investigation_id)
        .first()
    )
    if not narrative:
        narrative = build_investigation_narrative(
            db,
            inv,
            evidence_files=filter_analyzable_evidence(
                db.query(EvidenceFile).filter(EvidenceFile.investigation_id == investigation_id).all()
            ),
            records=db.query(EvidenceRecord).filter(EvidenceRecord.investigation_id == investigation_id).all(),
            entities=db.query(ExtractedEntity).filter(ExtractedEntity.investigation_id == investigation_id).all(),
            timeline_events=db.query(TimelineEvent).filter(TimelineEvent.investigation_id == investigation_id).all(),
            consistency_findings=db.query(ConsistencyFinding).filter(ConsistencyFinding.investigation_id == investigation_id).all(),
            ecve_findings=db.query(ECVEFinding).filter(ECVEFinding.investigation_id == investigation_id).all(),
            entity_candidates=db.query(EntityResolutionCandidate).filter(EntityResolutionCandidate.investigation_id == investigation_id).all(),
            evidence_gaps=db.query(EvidenceGap).filter(EvidenceGap.investigation_id == investigation_id).all(),
        )
    if payload.edited_summary is not None:
        narrative.edited_summary = payload.edited_summary
    if payload.reviewer_notes is not None:
        narrative.reviewer_notes = payload.reviewer_notes
    narrative.updated_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(narrative)
    return InvestigationNarrativeResponse.model_validate(narrative)


@router.post("/narrative/{investigation_id}/regenerate", response_model=InvestigationNarrativeResponse)
def regenerate_investigation_narrative(
    investigation_id: str,
    db: Session = Depends(get_db),
    current_user: WorkspaceUser = Depends(get_current_user),
):
    inv = get_owned_investigation(db, investigation_id, current_user.uid)
    check_guest_feature_enabled(current_user, "ml")
    with workspace_operation(db, current_user, "REGENERATE_NARRATIVE", investigation_id):
        guard_evidence_mutation(db, current_user, investigation_id)
        with acquire_interactive_ml_slot(db, raise_on_busy=True):
            narrative = build_investigation_narrative(
                db,
                inv,
                evidence_files=filter_analyzable_evidence(
                    db.query(EvidenceFile).filter(EvidenceFile.investigation_id == investigation_id).all()
                ),
                records=db.query(EvidenceRecord).filter(EvidenceRecord.investigation_id == investigation_id).all(),
                entities=db.query(ExtractedEntity).filter(ExtractedEntity.investigation_id == investigation_id).all(),
                timeline_events=db.query(TimelineEvent).filter(TimelineEvent.investigation_id == investigation_id).all(),
                consistency_findings=db.query(ConsistencyFinding).filter(ConsistencyFinding.investigation_id == investigation_id).all(),
                ecve_findings=db.query(ECVEFinding).filter(ECVEFinding.investigation_id == investigation_id).all(),
                entity_candidates=db.query(EntityResolutionCandidate).filter(EntityResolutionCandidate.investigation_id == investigation_id).all(),
                evidence_gaps=db.query(EvidenceGap).filter(EvidenceGap.investigation_id == investigation_id).all(),
                overwrite_user_summary=True,
            )
            invalidate_investigation_cache(db, investigation_id)
            db.commit()
            db.refresh(narrative)
    return InvestigationNarrativeResponse.model_validate(narrative)


# --- 5. Investigation Readiness Assessment ---

@router.get("/readiness/{investigation_id}", response_model=ReadinessAssessmentResponse)
def get_investigation_readiness(
    investigation_id: str,
    db: Session = Depends(get_db),
    current_user: WorkspaceUser = Depends(get_current_user),
):
    get_owned_investigation(db, investigation_id, current_user.uid)
    existing = (
        db.query(ReadinessAssessment)
        .filter(ReadinessAssessment.investigation_id == investigation_id)
        .first()
    )
    if existing is not None:
        return ReadinessAssessmentResponse.model_validate(existing)
    with db_write_lock:
        readiness = _recompute_readiness_for_inv(db, investigation_id)
        db.commit()
        db.refresh(readiness)
        return ReadinessAssessmentResponse.model_validate(readiness)


# --- 6. Natural Language Investigation Search ---

@router.get("/search/{investigation_id}/nl", response_model=NLSearchResponse)
def natural_language_search(
    investigation_id: str,
    q: str = Query(..., min_length=2, max_length=256),
    db: Session = Depends(get_db),
    current_user: WorkspaceUser = Depends(get_current_user),
):
    get_owned_investigation(db, investigation_id, current_user.uid)
    data_version = compute_investigation_data_version(db, investigation_id)
    cache_key = compute_cache_key("nl_search", {"q": q.strip().lower()})
    cached = get_cached_result(
        db,
        owner_uid=current_user.uid,
        investigation_id=investigation_id,
        cache_key=cache_key,
        data_version=data_version,
    )
    if cached is not None:
        return NLSearchResponse(**cached)

    with acquire_interactive_ml_slot(db, raise_on_busy=True):
        payload = execute_natural_language_search(db, investigation_id, q)
    set_cached_result(
        db,
        owner_uid=current_user.uid,
        investigation_id=investigation_id,
        cache_key=cache_key,
        data_version=data_version,
        payload=payload,
    )
    return NLSearchResponse(**payload)


# --- 7. Reversible Finding Deduplication Groups ---

@router.get("/verification/{investigation_id}/groups", response_model=List[FindingGroupResponse])
def list_finding_groups(
    investigation_id: str,
    db: Session = Depends(get_db),
    current_user: WorkspaceUser = Depends(get_current_user),
):
    get_owned_investigation(db, investigation_id, current_user.uid)
    groups = (
        db.query(FindingGroup)
        .filter(FindingGroup.investigation_id == investigation_id)
        .order_by(FindingGroup.similarity_score.desc())
        .all()
    )
    return [FindingGroupResponse.model_validate(g) for g in groups]


@router.post("/verification/groups/{group_id}/toggle", response_model=FindingGroupResponse)
def toggle_finding_group(
    group_id: str,
    db: Session = Depends(get_db),
    current_user: WorkspaceUser = Depends(get_current_user),
):
    grp = db.query(FindingGroup).filter(FindingGroup.id == group_id).first()
    if not grp:
        ensure_vercel_demo_if_empty(db, current_user.uid)
        grp = db.query(FindingGroup).filter(FindingGroup.id == group_id).first()
    if not grp:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Finding group not found.")
    get_owned_investigation(db, grp.investigation_id, current_user.uid)
    grp.is_collapsed = not grp.is_collapsed
    db.commit()
    db.refresh(grp)
    return FindingGroupResponse.model_validate(grp)
