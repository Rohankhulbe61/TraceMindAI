"""EvidenceX Consistency Analysis API routes."""

from typing import Dict, Optional
from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.auth.local_workspace import WorkspaceUser, get_current_user
from app.auth.ownership import get_owned_investigation
from app.database import get_db
from app.models.entities import ConsistencyFinding
from app.schemas.schemas import ConsistencyFindingResponse, ConsistencyResponse

router = APIRouter(prefix="/api/consistency", tags=["EvidenceX"])


def _fetch_consistency(
    db: Session,
    investigation_id: str,
    owner_uid: str,
    inconsistency_type: Optional[str] = None,
    severity: Optional[str] = None,
) -> ConsistencyResponse:
    get_owned_investigation(db, investigation_id, owner_uid)

    query = db.query(ConsistencyFinding).filter(ConsistencyFinding.investigation_id == investigation_id)
    if inconsistency_type:
        query = query.filter(ConsistencyFinding.inconsistency_type == inconsistency_type.upper())
    if severity:
        query = query.filter(ConsistencyFinding.severity == severity.upper())

    findings = query.order_by(ConsistencyFinding.created_at.desc()).all()
    by_type: Dict[str, int] = {}
    for f in findings:
        by_type[f.inconsistency_type] = by_type.get(f.inconsistency_type, 0) + 1

    from app.models.entities import InvestigationNarrative
    narrative = db.query(InvestigationNarrative).filter_by(investigation_id=investigation_id).first()
    checks = (narrative.sections_json or {}).get("structured_analysis", {}).get("ordering_checks", {}) if narrative else {}
    return ConsistencyResponse(
        investigation_id=investigation_id,
        total_findings=len(findings),
        by_type=by_type,
        findings=[ConsistencyFindingResponse.model_validate(f).model_copy(update=checks.get(f.id, {})) for f in findings],
    )


@router.get("/{investigation_id}", response_model=ConsistencyResponse)
def get_consistency_overview(
    investigation_id: str,
    inconsistency_type: Optional[str] = Query(default=None),
    severity: Optional[str] = Query(default=None),
    db: Session = Depends(get_db),
    current_user: WorkspaceUser = Depends(get_current_user),
):
    return _fetch_consistency(db, investigation_id, current_user.uid, inconsistency_type, severity)


@router.get("/{investigation_id}/findings", response_model=ConsistencyResponse)
def get_consistency_findings(
    investigation_id: str,
    inconsistency_type: Optional[str] = Query(default=None),
    severity: Optional[str] = Query(default=None),
    db: Session = Depends(get_db),
    current_user: WorkspaceUser = Depends(get_current_user),
):
    return _fetch_consistency(db, investigation_id, current_user.uid, inconsistency_type, severity)
