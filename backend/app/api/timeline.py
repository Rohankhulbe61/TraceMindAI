"""ChronoTrace Timeline API routes."""

from typing import Optional
from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.auth.local_workspace import WorkspaceUser, get_current_user
from app.auth.ownership import get_owned_investigation
from app.database import get_db
from app.models.entities import EvidenceRecord, TimelineEvent
from app.schemas.schemas import TimelineEventResponse, TimelineResponse
from app.services.embedding_service import _record_vectors, get_embedding_model, reuse_record_vectors
from app.services.interactive_guard import (
    acquire_interactive_ml_slot,
    compute_cache_key,
    compute_investigation_data_version,
    get_cached_result,
    set_cached_result,
)
from app.services.timeline_service import build_advanced_timeline_insights

router = APIRouter(prefix="/api/timeline", tags=["ChronoTrace"])


def _fetch_timeline(
    db: Session,
    investigation_id: str,
    owner_uid: str,
    source_filename: Optional[str] = None,
    category: Optional[str] = None,
    timestamp_status: Optional[str] = None,
    entity: Optional[str] = None,
    transaction_only: bool = False,
    q: Optional[str] = None,
) -> TimelineResponse:
    get_owned_investigation(db, investigation_id, owner_uid)

    query = db.query(TimelineEvent).filter(TimelineEvent.investigation_id == investigation_id)
    if source_filename:
        query = query.filter(TimelineEvent.source_filename == source_filename)
    if category:
        query = query.filter(TimelineEvent.event_category == category.upper())
    if timestamp_status:
        query = query.filter(TimelineEvent.timestamp_status == timestamp_status.upper())
    if transaction_only:
        query = query.filter(TimelineEvent.event_category == "TRANSACTION")
    if entity:
        ent_like = f"%{entity.strip()}%"
        query = query.filter(TimelineEvent.description.ilike(ent_like))
    if q:
        like_term = f"%{q.strip()}%"
        query = query.filter(TimelineEvent.description.ilike(like_term))

    events = query.all()
    events.sort(
        key=lambda e: (
            0 if e.normalized_timestamp is not None else 1,
            e.normalized_timestamp.timestamp() if e.normalized_timestamp is not None else float("inf"),
            e.source_filename,
        )
    )

    valid_count = sum(1 for e in events if e.timestamp_status == "VALID")
    missing_count = sum(1 for e in events if e.timestamp_status == "MISSING_TIMESTAMP")
    discrepancy_count = sum(1 for e in events if e.timestamp_status == "DISCREPANCY_FLAGGED")

    data_version = compute_investigation_data_version(db, investigation_id)
    cache_key = compute_cache_key(
        "timeline_insights",
        {
            "source_filename": source_filename or "",
            "category": (category or "").upper(),
            "timestamp_status": (timestamp_status or "").upper(),
            "entity": (entity or "").strip().lower(),
            "transaction_only": bool(transaction_only),
            "q": (q or "").strip().lower(),
        },
    )
    cached_insights = get_cached_result(
        db,
        owner_uid=owner_uid,
        investigation_id=investigation_id,
        cache_key=cache_key,
        data_version=data_version,
    )
    if cached_insights is not None:
        insights = cached_insights
    else:
        with acquire_interactive_ml_slot(db, raise_on_busy=False) as acquired:
            if not acquired:
                # Graceful degradation keeps timeline exploration available under ML load
                insights = build_advanced_timeline_insights(events, include_semantic=False)
                insights["clustering_backend"] = "deferred-busy"
            else:
                with reuse_record_vectors():
                    if len(events) >= 2:
                        _, status_label = get_embedding_model()
                        cache = _record_vectors.get()
                        if cache is not None:
                            import numpy as np

                            rec_ids = {e.record_id for e in events if e.record_id}
                            rows = (
                                db.query(EvidenceRecord.content, EvidenceRecord.embedding_json)
                                .filter(
                                    EvidenceRecord.investigation_id == investigation_id,
                                    EvidenceRecord.id.in_(rec_ids),
                                    EvidenceRecord.embedding_model == status_label,
                                )
                                .all()
                            )
                            for content, emb in rows:
                                if emb:
                                    vec = np.asarray(emb, dtype=np.float32)
                                    cache.setdefault(content, vec)
                                    cache.setdefault((content or "")[:500], vec)
                    insights = build_advanced_timeline_insights(events)
                set_cached_result(
                    db,
                    owner_uid=owner_uid,
                    investigation_id=investigation_id,
                    cache_key=cache_key,
                    data_version=data_version,
                    payload=insights,
                )

    from app.models.entities import InvestigationNarrative
    narrative = db.query(InvestigationNarrative).filter_by(investigation_id=investigation_id).first()
    corrections = (narrative.sections_json or {}).get("structured_analysis", {}).get("corrections", {}) if narrative else {}
    return TimelineResponse(
        investigation_id=investigation_id,
        total_events=len(events),
        valid_count=valid_count,
        corrected_count=sum(e.timestamp_status == "CORRECTED" for e in events),
        missing_timestamp_count=missing_count,
        discrepancy_count=discrepancy_count,
        events=[TimelineEventResponse.model_validate(e).model_copy(update=corrections.get(e.record_id, {})) for e in events],
        insights=insights,
    )


@router.get("/{investigation_id}", response_model=TimelineResponse)
def get_timeline(
    investigation_id: str,
    source_filename: Optional[str] = Query(default=None),
    category: Optional[str] = Query(default=None),
    timestamp_status: Optional[str] = Query(default=None),
    entity: Optional[str] = Query(default=None),
    transaction_only: bool = Query(default=False),
    q: Optional[str] = Query(default=None),
    db: Session = Depends(get_db),
    current_user: WorkspaceUser = Depends(get_current_user),
):
    return _fetch_timeline(
        db,
        investigation_id,
        current_user.uid,
        source_filename,
        category,
        timestamp_status,
        entity,
        transaction_only,
        q,
    )


@router.get("/{investigation_id}/events", response_model=TimelineResponse)
def get_timeline_events(
    investigation_id: str,
    source_filename: Optional[str] = Query(default=None),
    category: Optional[str] = Query(default=None),
    timestamp_status: Optional[str] = Query(default=None),
    entity: Optional[str] = Query(default=None),
    transaction_only: bool = Query(default=False),
    q: Optional[str] = Query(default=None),
    db: Session = Depends(get_db),
    current_user: WorkspaceUser = Depends(get_current_user),
):
    return _fetch_timeline(
        db,
        investigation_id,
        current_user.uid,
        source_filename,
        category,
        timestamp_status,
        entity,
        transaction_only,
        q,
    )
