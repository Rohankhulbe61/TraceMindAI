"""ECVE Human Verification Centre API routes."""

from typing import Optional
from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from app.auth.local_workspace import WorkspaceUser, get_current_user
from app.auth.ownership import ensure_vercel_demo_if_empty, get_owned_investigation
from app.database import get_db
from app.models.entities import ConsistencyFinding, ECVEFinding, ReadinessAssessment, ReviewAuditLog, TimelineEvent
from app.schemas.schemas import (
    AuditLogResponse,
    ECVEFindingResponse,
    ReviewActionRequest,
    VerificationOverviewResponse,
)
from app.services.activity_service import record_activity
from app.services.verification_service import apply_review_action

router = APIRouter(prefix="/api/verification", tags=["ECVE Verification"])


def _resolve_reviewer_identity(requested: Optional[str], user: WorkspaceUser) -> str:
    req = (requested or "").strip()
    if req and req != "Lead Investigator":
        return req
    if user.name and user.name.strip() and user.name.strip() != "Lead Investigator":
        return user.name.strip()
    if user.email and user.email.strip():
        return user.email.strip()
    return "Local Investigator"


@router.post("/{finding_id}/review")
def review_finding(
    finding_id: str,
    payload: ReviewActionRequest,
    db: Session = Depends(get_db),
    current_user: WorkspaceUser = Depends(get_current_user),
):
    # Verify target belongs to an investigation owned by current_user
    ensure_vercel_demo_if_empty(db, current_user.uid)
    target_inv_id = None
    if payload.target_type == "ECVE_FINDING":
        item = db.query(ECVEFinding).filter(ECVEFinding.id == finding_id).first()
        target_inv_id = item.investigation_id if item else None
    elif payload.target_type == "CONSISTENCY_FINDING":
        item = db.query(ConsistencyFinding).filter(ConsistencyFinding.id == finding_id).first()
        target_inv_id = item.investigation_id if item else None
    else:
        item = db.query(TimelineEvent).filter(TimelineEvent.id == finding_id).first()
        target_inv_id = item.investigation_id if item else None

    if not target_inv_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Finding not found.")
    get_owned_investigation(db, target_inv_id, current_user.uid)

    resolved_payload = payload.model_copy(
        update={"reviewer": _resolve_reviewer_identity(payload.reviewer, current_user)}
    )
    result = apply_review_action(db, finding_id, resolved_payload)
    # Invalidate persisted readiness so the next GET recomputes with the updated review ratio
    db.query(ReadinessAssessment).filter(ReadinessAssessment.investigation_id == target_inv_id).delete(
        synchronize_session=False
    )
    db.commit()
    record_activity(
        db,
        owner_uid=current_user.uid,
        event_type="FINDING_REVIEWED",
        title=f"Marked {finding_id} as {payload.review_status}",
        actor_email=current_user.email,
        investigation_id=target_inv_id,
        target_id=finding_id,
        notify_level="success",
        notify_message=f"Verification decision '{payload.review_status}' saved for {finding_id}.",
    )
    return result


@router.get("/{investigation_id}", response_model=VerificationOverviewResponse)
def get_verification_overview(
    investigation_id: str,
    review_status: Optional[str] = Query(default=None),
    db: Session = Depends(get_db),
    current_user: WorkspaceUser = Depends(get_current_user),
):
    get_owned_investigation(db, investigation_id, current_user.uid)

    query = db.query(ECVEFinding).filter(ECVEFinding.investigation_id == investigation_id)
    if review_status:
        query = query.filter(ECVEFinding.review_status == review_status.upper())
        if review_status.upper() == "PENDING":
            from sqlalchemy import func
            query = query.filter(func.coalesce(ECVEFinding.score_breakdown_json["label"].as_string(), "") != "explained")

    findings = query.order_by(ECVEFinding.created_at.desc()).all()
    audits = (
        db.query(ReviewAuditLog)
        .filter(ReviewAuditLog.investigation_id == investigation_id)
        .order_by(ReviewAuditLog.created_at.desc())
        .limit(50)
        .all()
    )

    observed = [ECVEFindingResponse.model_validate(f) for f in findings if f.ecve_level == "OBSERVED_FACT"]
    correlated = [ECVEFindingResponse.model_validate(f) for f in findings if f.ecve_level == "CORRELATED_FINDING"]
    hypotheses = [ECVEFindingResponse.model_validate(f) for f in findings if f.ecve_level == "INVESTIGATIVE_HYPOTHESIS"]

    return VerificationOverviewResponse(
        investigation_id=investigation_id,
        observed_facts=observed,
        correlated_findings=correlated,
        investigative_hypotheses=hypotheses,
        audit_logs=[AuditLogResponse.model_validate(a) for a in audits],
    )
