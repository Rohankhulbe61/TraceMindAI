"""TraceMind Core Analysis, Queued Job Execution, Graph, and Semantic Search API routes."""

from collections import Counter
from datetime import timezone
from heapq import nsmallest
from typing import Literal, Optional

from pydantic import BaseModel
from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy import or_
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
from app.services.cdr_service import normalize_party
from app.services.cdr_device_analysis import analyze_cdr_devices
from app.services.cdr_tower_analysis import analyze_cdr_towers
from app.services.cdr_anomalies import analyze_calls
from app.services.interactive_guard import (
    acquire_interactive_ml_slot,
    compute_cache_key,
    compute_investigation_data_version,
    get_cached_result,
    set_cached_result,
)

router = APIRouter(prefix="/api/analysis", tags=["Analysis"])


@router.get("/{investigation_id}/cdr")
def list_cdr_sources(investigation_id: str, db: Session = Depends(get_db),
                     current_user: WorkspaceUser = Depends(get_current_user)):
    get_owned_investigation(db, investigation_id, current_user.uid)
    files = db.query(EvidenceFile.id, EvidenceFile.original_filename, EvidenceFile.metadata_json).filter_by(
        investigation_id=investigation_id, owner_uid=current_user.uid, file_format="CSV",
    ).order_by(EvidenceFile.uploaded_at.desc(), EvidenceFile.id).all()
    return [{"id": row.id, "filename": row.original_filename, "quality": row.metadata_json}
            for row in files if (row.metadata_json or {}).get("is_cdr")]


@router.get("/{investigation_id}/cdr/devices")
def get_cdr_devices(
    investigation_id: str,
    fallback_party: Literal["none", "caller", "callee"] = "none",
    db: Session = Depends(get_db),
    current_user: WorkspaceUser = Depends(get_current_user),
):
    get_owned_investigation(db, investigation_id, current_user.uid)
    rows = (
        db.query(EvidenceRecord.timestamp_normalized, EvidenceRecord.structured_json, EvidenceRecord.evidence_id,
                 EvidenceRecord.source_filename, EvidenceRecord.page_or_row, EvidenceRecord.id)
        .join(EvidenceFile, EvidenceFile.id == EvidenceRecord.evidence_id)
        .filter(
            EvidenceRecord.investigation_id == investigation_id,
            EvidenceFile.investigation_id == investigation_id,
            EvidenceFile.owner_uid == current_user.uid,
            EvidenceFile.metadata_json["is_cdr"].as_boolean().is_(True),
            EvidenceRecord.timestamp_normalized.isnot(None),
        )
        .order_by(EvidenceRecord.timestamp_normalized, EvidenceRecord.evidence_id, EvidenceRecord.record_index)
        .yield_per(1000)
    )
    return analyze_cdr_devices(rows, fallback_party)


def _cdr_records(db, investigation_id, evidence_id, owner_uid):
    get_owned_investigation(db, investigation_id, owner_uid)
    evidence = db.query(EvidenceFile.metadata_json).filter_by(
        id=evidence_id, investigation_id=investigation_id, owner_uid=owner_uid,
    ).first()
    if not evidence or not (evidence.metadata_json or {}).get("is_cdr"):
        raise HTTPException(404, "CDR source not found.")
    return db.query(EvidenceRecord).filter_by(investigation_id=investigation_id, evidence_id=evidence_id)


@router.get("/{investigation_id}/cdr/{evidence_id}/towers")
def get_cdr_towers(
    investigation_id: str,
    evidence_id: str,
    subscriber: str = Query(..., min_length=1, max_length=100),
    fallback_party: Literal["none", "caller", "callee"] = "none",
    db: Session = Depends(get_db),
    current_user: WorkspaceUser = Depends(get_current_user),
):
    records = _cdr_records(db, investigation_id, evidence_id, current_user.uid)
    number = normalize_party(subscriber)
    if not number:
        raise HTTPException(422, "Enter a valid subscriber number.")
    rows = (
        records.with_entities(EvidenceRecord.timestamp_normalized, EvidenceRecord.structured_json,
                              EvidenceRecord.page_or_row, EvidenceRecord.id)
        .filter(EvidenceRecord.timestamp_normalized.isnot(None))
        .order_by(EvidenceRecord.timestamp_normalized, EvidenceRecord.record_index)
        .yield_per(1000)
    )
    return analyze_cdr_towers(rows, number, fallback_party)


@router.get("/{investigation_id}/cdr/{evidence_id}/summary")
def get_cdr_summary(investigation_id: str, evidence_id: str, db: Session = Depends(get_db),
                    current_user: WorkspaceUser = Depends(get_current_user)):
    records = _cdr_records(db, investigation_id, evidence_id, current_user.uid)
    hours = [0] * 24
    activity = [[0] * 24 for _ in range(7)]
    parties = set()
    pairs = Counter()
    event_types = Counter()
    total_duration = duration_count = 0
    for stamp, row in records.with_entities(
        EvidenceRecord.timestamp_normalized, EvidenceRecord.structured_json,
    ).yield_per(1000):
        utc_stamp = stamp.astimezone(timezone.utc) if stamp.tzinfo else stamp
        hours[utc_stamp.hour] += 1
        activity[utc_stamp.weekday()][utc_stamp.hour] += 1
        parties.update((row["caller"], row["callee"]))
        pairs[tuple(sorted((row["caller"], row["callee"])))] += 1
        event_types[row["event_type"]] += 1
        if row["duration_seconds"] is not None:
            total_duration += row["duration_seconds"]
            duration_count += 1
    return {
        "unique_parties": len(parties),
        "hours_utc": hours,
        "activity_utc": activity,
        "total_duration_seconds": total_duration,
        "duration_count": duration_count,
        "event_types": dict(event_types.most_common(10)),
        "pair_count": len(pairs),
        "top_pairs": [{"party_a": a, "party_b": b, "count": count}
                      for (a, b), count in nsmallest(10, pairs.items(), key=lambda item: (-item[1], item[0]))],
    }


def _party_records(records, party):
    number = normalize_party(party)
    if not number:
        raise HTTPException(422, "Enter a valid phone number.")
    return records.filter(or_(EvidenceRecord.structured_json["caller"].as_string() == number,
                              EvidenceRecord.structured_json["callee"].as_string() == number))


@router.get("/{investigation_id}/cdr/{evidence_id}/anomalies")
def get_cdr_anomalies(
    investigation_id: str, evidence_id: str, party: str = Query(..., min_length=1, max_length=100),
    kind: Literal["all", "spike", "short_calls", "new_contact"] = "all",
    page: int = Query(1, ge=1, le=100_000), db: Session = Depends(get_db),
    current_user: WorkspaceUser = Depends(get_current_user),
):
    records = _cdr_records(db, investigation_id, evidence_id, current_user.uid)
    rows = (
        _party_records(records, party)
        .with_entities(EvidenceRecord.timestamp_normalized, EvidenceRecord.structured_json,
                       EvidenceRecord.page_or_row, EvidenceRecord.id)
        .order_by(EvidenceRecord.timestamp_normalized, EvidenceRecord.record_index)
        .yield_per(1000)
    )
    return analyze_calls(rows, normalize_party(party), kind, page)


@router.get("/{investigation_id}/cdr/{evidence_id}/records")
def get_cdr_records(investigation_id: str, evidence_id: str, page: int = Query(1, ge=1, le=100_000),
                    party: str = Query("", max_length=100), db: Session = Depends(get_db),
                    current_user: WorkspaceUser = Depends(get_current_user)):
    records = _cdr_records(db, investigation_id, evidence_id, current_user.uid)
    if party:
        records = _party_records(records, party)
    total = records.count()
    rows = (
        records.order_by(EvidenceRecord.timestamp_normalized, EvidenceRecord.record_index)
        .offset((page - 1) * 25).limit(25).all()
    )
    return {"total": total, "records": [
        {**row.structured_json, "id": row.id, "source_location": row.page_or_row,
         "timestamp_utc": (row.timestamp_normalized.astimezone(timezone.utc) if row.timestamp_normalized.tzinfo
                           else row.timestamp_normalized.replace(tzinfo=timezone.utc)).isoformat()}
        for row in rows
    ]}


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


@router.get("/{investigation_id}/ipdr/destinations")
def get_ipdr_destinations(investigation_id: str, db: Session = Depends(get_db),
                          current_user: WorkspaceUser = Depends(get_current_user)):
    from app.services.ipdr_intelligence import destinations
    from app.config import settings
    _ipdr_analysis(db, investigation_id, current_user.uid)
    return {"destinations": destinations(_ipdr_records(db, investigation_id), limit=1000),
            "external_enabled": settings.ipdr_external_lookups_enabled}


@router.post("/{investigation_id}/ipdr/dns")
def get_ipdr_dns(investigation_id: str, ip: str, db: Session = Depends(get_db),
                 current_user: WorkspaceUser = Depends(get_current_user)):
    from app.services.ipdr_intelligence import reverse_dns
    _ipdr_analysis(db, investigation_id, current_user.uid)
    if not any((r.structured_json or {}).get("dest_ip") == ip for r in _ipdr_records(db, investigation_id)):
        raise HTTPException(status_code=404, detail="Destination not found in investigation")
    try:
        return reverse_dns(ip)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Public IP required") from exc


@router.post("/{investigation_id}/ipdr/reputation")
def get_ipdr_reputation(investigation_id: str, ip: str,
                        db: Session = Depends(get_db),
                        current_user: WorkspaceUser = Depends(get_current_user)):
    from app.services.ipdr_intelligence import reputation
    _ipdr_analysis(db, investigation_id, current_user.uid)
    if not any((r.structured_json or {}).get("dest_ip") == ip for r in _ipdr_records(db, investigation_id)):
        raise HTTPException(status_code=404, detail="Destination not found in investigation")
    try:
        return reputation(ip)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="A public IP is required") from exc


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
