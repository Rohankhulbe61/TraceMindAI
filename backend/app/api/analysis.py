"""TraceMind Core Analysis, Queued Job Execution, Graph, and Semantic Search API routes."""

from typing import Optional

from pydantic import BaseModel
from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy.orm import Session

from app.auth.local_workspace import WorkspaceUser, get_current_user
from app.auth.ownership import get_owned_investigation
from app.database import get_db
from app.models.entities import (
    AnalysisJob,
    ECVEFinding,
    EntityResolutionCandidate,
    EvidenceFile,
    EvidenceGap,
    EvidenceRecord,
    ExtractedEntity,
    TimelineEvent,
    InvestigationNarrative,
)
from app.schemas.schemas import (
    AnalysisJobResponse,
    AnalysisRunRequest,
    AnalysisRunSummary,
    ECVEFindingResponse,
    GraphResponse,
    SearchResponse,
)
from app.services.activity_service import record_activity
from app.services.analysis_job_service import (
    cancel_analysis_job,
    execute_analysis_sync,
    serialize_job,
    submit_analysis_job,
)
from app.services.analysis_orchestrator import filter_analyzable_evidence
from app.services.correlation_service import build_evidence_graph, search_records
from app.services.interactive_guard import (
    acquire_interactive_ml_slot,
    compute_cache_key,
    compute_investigation_data_version,
    get_cached_result,
    set_cached_result,
)

router = APIRouter(prefix="/api/analysis", tags=["Analysis"])


def _ipdr_analysis(db: Session, investigation_id: str, owner_uid: str):
    get_owned_investigation(db, investigation_id, owner_uid)
    narrative = db.query(InvestigationNarrative).filter_by(investigation_id=investigation_id).first()
    analysis = (narrative.sections_json or {}).get("ipdr_analysis") if narrative else None
    if analysis is None:
        raise HTTPException(status_code=404, detail="No IPDR analysis found. Run analysis first.")
    return analysis


def _ipdr_records(db: Session, investigation_id: str):
    files = db.query(EvidenceFile).filter_by(investigation_id=investigation_id).all()
    ids = [ev.id for ev in files if (ev.metadata_json or {}).get("is_ipdr")]
    if not ids:
        return []
    return db.query(EvidenceRecord).filter(EvidenceRecord.evidence_id.in_(ids)).all()


@router.get("/{investigation_id}/ipdr")
def get_ipdr_results(investigation_id: str, db: Session = Depends(get_db),
                     current_user: WorkspaceUser = Depends(get_current_user)):
    analysis = _ipdr_analysis(db, investigation_id, current_user.uid)
    return {key: value for key, value in analysis.items() if key != "profiles"}


@router.get("/{investigation_id}/ipdr/subscriber/{msisdn}")
def get_ipdr_subscriber(investigation_id: str, msisdn: str,
                        db: Session = Depends(get_db),
                        current_user: WorkspaceUser = Depends(get_current_user)):
    from app.services.ipdr_service import subscriber_graph
    analysis = _ipdr_analysis(db, investigation_id, current_user.uid)
    profile = analysis["profiles"].get(msisdn)
    if profile is None:
        raise HTTPException(status_code=404, detail="Subscriber not found in IPDR")
    return {"profile": profile, "graph": subscriber_graph(_ipdr_records(db, investigation_id), msisdn)}


@router.get("/{investigation_id}/ipdr/attribution")
def get_ipdr_attribution(investigation_id: str,
                         public_ip: str = Query(...), public_port: int = Query(..., ge=0, le=65535),
                         protocol: str = Query(..., min_length=1), at_ist: str = Query(..., min_length=1),
                         db: Session = Depends(get_db),
                         current_user: WorkspaceUser = Depends(get_current_user)):
    from app.services.ipdr_service import attribute
    _ipdr_analysis(db, investigation_id, current_user.uid)
    try:
        return attribute(_ipdr_records(db, investigation_id), public_ip, public_port, protocol, at_ist)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/{investigation_id}/ipdr/rows")
def get_ipdr_source_rows(investigation_id: str, numbers: str = Query(..., min_length=1),
                         db: Session = Depends(get_db),
                         current_user: WorkspaceUser = Depends(get_current_user)):
    _ipdr_analysis(db, investigation_id, current_user.uid)
    requested = {int(x) for x in numbers.split(",") if x.strip().isdigit()}
    if not requested or len(requested) > 50:
        raise HTTPException(status_code=422, detail="Request 1 to 50 source row numbers")
    rows = [r for r in _ipdr_records(db, investigation_id)
            if (r.structured_json or {}).get("source_row") in requested]
    return {"rows": [{"source_file": r.source_filename, "source_row": r.structured_json["source_row"],
                       "fields": {k: v for k, v in r.structured_json.items() if k not in {"source_row", "is_duplicate"}}}
                      for r in rows]}


class MappingConfirmation(BaseModel):
    mappings: list[dict]


def _schema_mapping_evidence(db, investigation_id, evidence_id):
    evidence = db.query(EvidenceFile).filter_by(id=evidence_id, investigation_id=investigation_id).first()
    if evidence is None or not (evidence.metadata_json or {}).get("is_structured_log"):
        raise HTTPException(status_code=404, detail="Structured log evidence not found")
    records = (db.query(EvidenceRecord).filter_by(evidence_id=evidence_id)
               .order_by(EvidenceRecord.record_index).limit(10000).all())
    from app.services.schema_mapping_service import suggest_mapping

    events = [
        {"source": row.get("source") or "", "type": row.get("type") or "", "fields": row.get("fields") or {}}
        for record in records if not (row := record.structured_json or {}).get("is_duplicate")
    ]
    return evidence, suggest_mapping(events)


@router.get("/{investigation_id}/schema-mapping/{evidence_id}")
def get_schema_mapping(
    investigation_id: str, evidence_id: str, db: Session = Depends(get_db),
    current_user: WorkspaceUser = Depends(get_current_user),
):
    get_owned_investigation(db, investigation_id, current_user.uid)
    evidence, suggestions = _schema_mapping_evidence(db, investigation_id, evidence_id)
    return {"suggestions": suggestions, "confirmed": evidence.metadata_json.get("confirmed_schema_mapping")}


@router.put("/{investigation_id}/schema-mapping/{evidence_id}")
def confirm_schema_mapping(
    investigation_id: str, evidence_id: str, payload: MappingConfirmation,
    db: Session = Depends(get_db), current_user: WorkspaceUser = Depends(get_current_user),
):
    get_owned_investigation(db, investigation_id, current_user.uid)
    evidence, suggestions = _schema_mapping_evidence(db, investigation_id, evidence_id)
    if any(row not in suggestions for row in payload.mappings):
        raise HTTPException(status_code=422, detail="Confirm mappings from the current suggestions")
    evidence.metadata_json = dict(evidence.metadata_json, confirmed_schema_mapping=payload.mappings)
    db.commit()
    return {"confirmed": payload.mappings}


@router.post("/{investigation_id}/run", response_model=AnalysisRunSummary)
def run_analysis(
    investigation_id: str,
    payload: Optional[AnalysisRunRequest] = None,
    db: Session = Depends(get_db),
    current_user: WorkspaceUser = Depends(get_current_user),
):
    inv = get_owned_investigation(db, investigation_id, current_user.uid)
    req = payload or AnalysisRunRequest()
    result = execute_analysis_sync(
        db=db,
        user=current_user,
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
        title=(f"IPDR analysis completed on {inv.id} ({result['ipdr_leads_created']} review leads)"
               if result.get("ipdr_leads_created") is not None
               else f"AI analysis completed on {inv.id} ({result['ecve_findings_created']} ECVE findings)"),
        actor_email=current_user.email,
        investigation_id=inv.id,
        target_id=inv.id,
        notify_level="info",
        notify_message=(
            f"Analyzed {result['records_analyzed']:,} IPDR sessions and ranked {result['ipdr_leads_created']} review leads."
            if result.get("ipdr_leads_created") is not None else
            f"Generated {result['timeline_events_created']} timeline events, "
            f"{result['consistency_findings_created']} consistency flags, and "
            f"{result['ecve_findings_created']} ECVE items requiring verification."
        ),
    )
    return AnalysisRunSummary(**result)


@router.post("/{investigation_id}/jobs", response_model=AnalysisJobResponse)
def enqueue_analysis_job(
    investigation_id: str,
    response: Response,
    payload: Optional[AnalysisRunRequest] = None,
    db: Session = Depends(get_db),
    current_user: WorkspaceUser = Depends(get_current_user),
):
    inv = get_owned_investigation(db, investigation_id, current_user.uid)
    req = payload or AnalysisRunRequest()
    job_dict, created_new = submit_analysis_job(
        db=db,
        user=current_user,
        investigation=inv,
        params={
            "weight_semantic": req.weight_semantic,
            "weight_entity": req.weight_entity,
            "weight_temporal": req.weight_temporal,
            "correlation_threshold": req.correlation_threshold,
        },
        idempotency_key=req.idempotency_key,
    )
    response.status_code = status.HTTP_202_ACCEPTED if created_new else status.HTTP_200_OK
    return AnalysisJobResponse(**job_dict)


@router.get("/{investigation_id}/jobs/active", response_model=Optional[AnalysisJobResponse])
def get_active_investigation_job(
    investigation_id: str,
    db: Session = Depends(get_db),
    current_user: WorkspaceUser = Depends(get_current_user),
):
    get_owned_investigation(db, investigation_id, current_user.uid)
    job = (
        db.query(AnalysisJob)
        .filter(
            AnalysisJob.investigation_id == investigation_id,
            AnalysisJob.owner_uid == current_user.uid,
            AnalysisJob.status.in_(["QUEUED", "RUNNING"]),
        )
        .order_by(AnalysisJob.created_at.desc())
        .first()
    )
    if not job:
        return None
    return AnalysisJobResponse(**serialize_job(db, job))


@router.get("/jobs/{job_id}", response_model=AnalysisJobResponse)
def get_analysis_job_status(
    job_id: str,
    db: Session = Depends(get_db),
    current_user: WorkspaceUser = Depends(get_current_user),
):
    job = (
        db.query(AnalysisJob)
        .filter(AnalysisJob.id == job_id, AnalysisJob.owner_uid == current_user.uid)
        .first()
    )
    if not job:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Analysis job not found.")
    return AnalysisJobResponse(**serialize_job(db, job))


@router.post("/jobs/{job_id}/cancel", response_model=AnalysisJobResponse)
def cancel_queued_analysis_job(
    job_id: str,
    db: Session = Depends(get_db),
    current_user: WorkspaceUser = Depends(get_current_user),
):
    job_dict = cancel_analysis_job(db, current_user, job_id)
    return AnalysisJobResponse(**job_dict)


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

    from app.services.correlation_service import distinct_counts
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
        "entity_counts": distinct_counts(entities),
        "entity_counts_distinct": distinct_counts(entities),
        "entity_counts_occurrences": entity_counts,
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

    from app.models.entities import InvestigationNarrative
    from app.models.entities import ConsistencyFinding
    from app.services.correlation_service import distinct_counts
    narrative = db.query(InvestigationNarrative).filter_by(investigation_id=investigation_id).first()
    graph_data = build_evidence_graph(
        structured_analysis=(narrative.sections_json or {}).get("structured_analysis") if narrative else None,
        investigation_id=investigation_id,
        evidence_files=evidence_files,
        records=records,
        entities=entities,
        timeline_events=timeline_events,
        ecve_findings=ecve_findings,
        entity_candidates=entity_candidates,
        evidence_gaps=evidence_gaps,
        consistency_findings=db.query(ConsistencyFinding).filter_by(investigation_id=investigation_id).all(),
    )
    graph_data["stats"]["entity_counts_distinct"] = distinct_counts(entities)
    return GraphResponse(**graph_data)


@router.get("/{investigation_id}/search", response_model=SearchResponse)
def search_investigation_evidence(
    investigation_id: str,
    q: str = Query(..., min_length=1, max_length=256),
    mode: str = Query(default="hybrid", pattern="^(hybrid|semantic|entity|transaction|email|keyword)$"),
    db: Session = Depends(get_db),
    current_user: WorkspaceUser = Depends(get_current_user),
):
    get_owned_investigation(db, investigation_id, current_user.uid)
    data_version = compute_investigation_data_version(db, investigation_id)
    cache_key = compute_cache_key("semantic_search", {"q": q.strip().lower(), "mode": mode})
    cached = get_cached_result(
        db,
        owner_uid=current_user.uid,
        investigation_id=investigation_id,
        cache_key=cache_key,
        data_version=data_version,
    )
    if cached is not None:
        return SearchResponse(**cached)

    records = db.query(EvidenceRecord).filter(EvidenceRecord.investigation_id == investigation_id).all()
    with acquire_interactive_ml_slot(db, raise_on_busy=True):
        results, _ = search_records(records, query=q, mode=mode)
    payload = {
        "investigation_id": investigation_id,
        "query": q,
        "search_mode": mode,
        "results": results,
    }
    set_cached_result(
        db,
        owner_uid=current_user.uid,
        investigation_id=investigation_id,
        cache_key=cache_key,
        data_version=data_version,
        payload=payload,
    )
    return SearchResponse(**payload)
