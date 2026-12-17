"""TraceMind Core Analysis, Graph, and Semantic Search API routes."""

from typing import Optional
from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from app.auth.local_workspace import WorkspaceUser, get_current_user
from app.auth.ownership import get_owned_investigation
from app.database import db_write_lock, get_db
from app.models.entities import (
    ECVEFinding,
    EntityResolutionCandidate,
    EvidenceFile,
    EvidenceGap,
    EvidenceRecord,
    ExtractedEntity,
    TimelineEvent,
)
from app.schemas.schemas import (
    AnalysisRunRequest,
    AnalysisRunSummary,
    ECVEFindingResponse,
    GraphResponse,
    SearchResponse,
)
from app.services.activity_service import record_activity
from app.services.analysis_orchestrator import filter_analyzable_evidence, run_investigation_analysis
from app.services.correlation_service import build_evidence_graph, search_records

router = APIRouter(prefix="/api/analysis", tags=["Analysis"])


@router.post("/{investigation_id}/run", response_model=AnalysisRunSummary)
def run_analysis(
    investigation_id: str,
    payload: Optional[AnalysisRunRequest] = None,
    db: Session = Depends(get_db),
    current_user: WorkspaceUser = Depends(get_current_user),
):
    with db_write_lock:
        inv = get_owned_investigation(db, investigation_id, current_user.uid)

        ev_count = (
            db.query(EvidenceFile)
            .filter(
                EvidenceFile.investigation_id == investigation_id,
                EvidenceFile.is_archive_container.is_(False),
                EvidenceFile.file_format != "ZIP",
            )
            .count()
        )
        if ev_count == 0:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Cannot run analysis: no analyzable evidence files uploaded for this investigation.",
            )

        req = payload or AnalysisRunRequest()
        result = run_investigation_analysis(
            db=db,
            investigation=inv,
            w_e=req.weight_semantic,
            w_m=req.weight_entity,
            w_t=req.weight_temporal,
            threshold=req.correlation_threshold,
        )

        record_activity(
            db,
            owner_uid=current_user.uid,
            event_type="ANALYSIS_COMPLETED",
            title=f"AI analysis completed on {inv.id} ({result['ecve_findings_created']} ECVE findings)",
            actor_email=current_user.email,
            investigation_id=inv.id,
            target_id=inv.id,
            notify_level="info",
            notify_message=(
                f"Generated {result['timeline_events_created']} timeline events, "
                f"{result['consistency_findings_created']} consistency flags, and "
                f"{result['ecve_findings_created']} ECVE items requiring verification."
            ),
        )
        return AnalysisRunSummary(**result)


@router.get("/{investigation_id}/results")
def get_analysis_results(
    investigation_id: str,
    db: Session = Depends(get_db),
    current_user: WorkspaceUser = Depends(get_current_user),
):
    inv = get_owned_investigation(db, investigation_id, current_user.uid)

    entities = db.query(ExtractedEntity).filter(ExtractedEntity.investigation_id == investigation_id).all()
    findings = (
        db.query(ECVEFinding)
        .filter(ECVEFinding.investigation_id == investigation_id)
        .order_by(ECVEFinding.algorithmic_score.desc().nullslast())
        .all()
    )

    entity_counts = {}
    unique_entities = {}
    for ent in entities:
        entity_counts[ent.entity_type] = entity_counts.get(ent.entity_type, 0) + 1
        key = (ent.entity_type, ent.normalized_value)
        if key not in unique_entities:
            unique_entities[key] = {
                "entity_type": ent.entity_type,
                "value": ent.value,
                "normalized_value": ent.normalized_value,
                "occurrences": 1,
            }
        else:
            unique_entities[key]["occurrences"] += 1

    return {
        "investigation_id": investigation_id,
        "last_analyzed_at": inv.last_analyzed_at,
        "entity_counts": entity_counts,
        "unique_entities": list(unique_entities.values()),
        "correlated_findings": [
            ECVEFindingResponse.model_validate(f)
            for f in findings
            if f.ecve_level == "CORRELATED_FINDING"
        ],
        "hypotheses": [
            ECVEFindingResponse.model_validate(f)
            for f in findings
            if f.ecve_level == "INVESTIGATIVE_HYPOTHESIS"
        ],
    }


@router.get("/{investigation_id}/graph", response_model=GraphResponse)
def get_analysis_graph(
    investigation_id: str,
    db: Session = Depends(get_db),
    current_user: WorkspaceUser = Depends(get_current_user),
):
    get_owned_investigation(db, investigation_id, current_user.uid)

    evidence_files = filter_analyzable_evidence(
        db.query(EvidenceFile).filter(EvidenceFile.investigation_id == investigation_id).all()
    )
    records = db.query(EvidenceRecord).filter(EvidenceRecord.investigation_id == investigation_id).all()
    entities = db.query(ExtractedEntity).filter(ExtractedEntity.investigation_id == investigation_id).all()
    timeline_events = db.query(TimelineEvent).filter(TimelineEvent.investigation_id == investigation_id).all()
    ecve_findings = db.query(ECVEFinding).filter(ECVEFinding.investigation_id == investigation_id).all()
    entity_candidates = (
        db.query(EntityResolutionCandidate)
        .filter(EntityResolutionCandidate.investigation_id == investigation_id)
        .all()
    )
    evidence_gaps = (
        db.query(EvidenceGap)
        .filter(EvidenceGap.investigation_id == investigation_id)
        .all()
    )

    graph_data = build_evidence_graph(
        investigation_id=investigation_id,
        evidence_files=evidence_files,
        records=records,
        entities=entities,
        timeline_events=timeline_events,
        ecve_findings=ecve_findings,
        entity_candidates=entity_candidates,
        evidence_gaps=evidence_gaps,
    )
    return GraphResponse(**graph_data)


@router.get("/{investigation_id}/search", response_model=SearchResponse)
def search_investigation_evidence(
    investigation_id: str,
    q: str = Query(..., min_length=1),
    mode: str = Query(default="hybrid", pattern="^(hybrid|semantic|entity|transaction|email|keyword)$"),
    db: Session = Depends(get_db),
    current_user: WorkspaceUser = Depends(get_current_user),
):
    get_owned_investigation(db, investigation_id, current_user.uid)

    records = db.query(EvidenceRecord).filter(EvidenceRecord.investigation_id == investigation_id).all()
    results, _ = search_records(records, query=q, mode=mode)
    return SearchResponse(
        investigation_id=investigation_id,
        query=q,
        search_mode=mode,
        results=results,
    )
