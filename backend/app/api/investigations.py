"""Investigation CRUD and lifecycle API routes for the local investigator workspace."""

from typing import List, Optional
from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.auth.local_workspace import WorkspaceUser, get_current_user
from app.auth.ownership import ensure_vercel_demo_if_empty, get_owned_investigation
from app.database import get_db
from app.models.entities import ECVEFinding, EvidenceFile, EvidenceRecord, Investigation
from app.schemas.schemas import (
    InvestigationCreate,
    InvestigationResponse,
    InvestigationUpdate,
)
from app.services.activity_service import record_activity
from app.services.quota_service import enforce_investigation_creation_quota
from app.utils.security import generate_id

router = APIRouter(prefix="/api/investigations", tags=["Investigations"])


def _investigation_counts(db: Session):
    def count_for(model, *filters):
        return (
            db.query(func.count(model.id))
            .filter(model.investigation_id == Investigation.id, *filters)
            .correlate(Investigation)
            .scalar_subquery()
        )

    return db.query(
        Investigation,
        count_for(EvidenceFile),
        count_for(EvidenceRecord),
        count_for(ECVEFinding),
        count_for(ECVEFinding, ECVEFinding.review_status == "PENDING"),
    )


def _enrich_investigation(db: Session, inv: Investigation) -> InvestigationResponse:
    return _response(*_investigation_counts(db).filter(Investigation.id == inv.id).one())


def _response(inv, ev_count, rec_count, fnd_count, pend_count) -> InvestigationResponse:
    return InvestigationResponse(
        id=inv.id,
        owner_uid=inv.owner_uid,
        title=inv.title,
        description=inv.description,
        notes=inv.notes,
        status=inv.status,
        is_demo=inv.is_demo,
        last_analyzed_at=inv.last_analyzed_at,
        created_at=inv.created_at,
        updated_at=inv.updated_at,
        evidence_count=ev_count,
        record_count=rec_count,
        finding_count=fnd_count,
        pending_review_count=pend_count,
    )


@router.post("", response_model=InvestigationResponse, status_code=status.HTTP_201_CREATED)
def create_investigation(
    payload: InvestigationCreate,
    db: Session = Depends(get_db),
    current_user: WorkspaceUser = Depends(get_current_user),
):
    enforce_investigation_creation_quota(db, current_user)
    inv_id = payload.id or generate_id("INV")
    existing = db.query(Investigation).filter(Investigation.id == inv_id).first()
    if existing:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Investigation ID '{inv_id}' already exists.",
        )

    inv = Investigation(
        id=inv_id,
        owner_uid=current_user.uid,
        title=payload.title.strip(),
        description=payload.description.strip(),
        notes=payload.notes.strip(),
        status="ACTIVE",
        is_demo=False,
    )
    db.add(inv)
    db.commit()
    db.refresh(inv)

    record_activity(
        db,
        owner_uid=current_user.uid,
        event_type="INVESTIGATION_CREATED",
        title=f"Created investigation {inv.id}: {inv.title}",
        actor_email=current_user.email,
        investigation_id=inv.id,
        target_id=inv.id,
    )
    return _enrich_investigation(db, inv)


@router.get("", response_model=List[InvestigationResponse])
def list_investigations(
    status_filter: Optional[str] = Query(default=None, alias="status"),
    db: Session = Depends(get_db),
    current_user: WorkspaceUser = Depends(get_current_user),
):
    ensure_vercel_demo_if_empty(db, current_user.uid)
    q = _investigation_counts(db).filter(Investigation.owner_uid == current_user.uid)
    if status_filter:
        q = q.filter(Investigation.status == status_filter.upper())
    items = q.order_by(Investigation.updated_at.desc()).all()
    return [_response(*row) for row in items]


@router.get("/{investigation_id}", response_model=InvestigationResponse)
def get_investigation(
    investigation_id: str,
    db: Session = Depends(get_db),
    current_user: WorkspaceUser = Depends(get_current_user),
):
    inv = get_owned_investigation(db, investigation_id, current_user.uid)
    return _enrich_investigation(db, inv)


@router.patch("/{investigation_id}", response_model=InvestigationResponse)
def update_investigation(
    investigation_id: str,
    payload: InvestigationUpdate,
    db: Session = Depends(get_db),
    current_user: WorkspaceUser = Depends(get_current_user),
):
    inv = get_owned_investigation(db, investigation_id, current_user.uid)
    if payload.title is not None:
        inv.title = payload.title.strip()
    if payload.description is not None:
        inv.description = payload.description.strip()
    if payload.notes is not None:
        inv.notes = payload.notes.strip()
    if payload.status is not None:
        inv.status = payload.status
    db.commit()
    db.refresh(inv)

    if payload.status is not None:
        record_activity(
            db,
            owner_uid=current_user.uid,
            event_type="INVESTIGATION_UPDATED",
            title=f"Investigation {inv.id} marked {inv.status}",
            actor_email=current_user.email,
            investigation_id=inv.id,
            target_id=inv.id,
        )
    return _enrich_investigation(db, inv)


@router.delete("/{investigation_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_investigation(
    investigation_id: str,
    db: Session = Depends(get_db),
    current_user: WorkspaceUser = Depends(get_current_user),
):
    inv = get_owned_investigation(db, investigation_id, current_user.uid)
    inv_title = inv.title
    db.delete(inv)
    db.commit()
    record_activity(
        db,
        owner_uid=current_user.uid,
        event_type="INVESTIGATION_DELETED",
        title=f"Deleted investigation {investigation_id} ({inv_title})",
        actor_email=current_user.email,
        target_id=investigation_id,
    )
    return None
