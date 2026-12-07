"""ChronoTrace Timeline API routes."""

from typing import Optional
from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.auth.local_workspace import WorkspaceUser, get_current_user
from app.auth.ownership import get_owned_investigation
from app.database import get_db
from app.models.entities import TimelineEvent
from app.schemas.schemas import TimelineEventResponse, TimelineResponse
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

    return TimelineResponse(
        investigation_id=investigation_id,
        total_events=len(events),
        valid_count=valid_count,
        missing_timestamp_count=missing_count,
        discrepancy_count=discrepancy_count,
        events=[TimelineEventResponse.model_validate(e) for e in events],
        insights=build_advanced_timeline_insights(events),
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
