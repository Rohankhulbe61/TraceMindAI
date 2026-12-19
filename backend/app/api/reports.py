"""PDF Report Generation API routes."""

from fastapi import APIRouter, Depends
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from app.auth.local_workspace import WorkspaceUser, get_current_user
from app.auth.ownership import get_owned_investigation
from app.database import get_db
from app.services.activity_service import record_activity
from app.services.quota_service import reserve_report_quota, workspace_operation
from app.services.report_service import generate_investigation_pdf

router = APIRouter(prefix="/api/reports", tags=["Reports"])


@router.post("/{investigation_id}/generate")
def generate_report(
    investigation_id: str,
    db: Session = Depends(get_db),
    current_user: WorkspaceUser = Depends(get_current_user),
):
    inv = get_owned_investigation(db, investigation_id, current_user.uid)
    with workspace_operation(db, current_user, "REPORT", inv.id):
        reserve_report_quota(db, current_user, inv.id)
        pdf_path = generate_investigation_pdf(db, inv)

    record_activity(
        db,
        owner_uid=current_user.uid,
        event_type="REPORT_GENERATED",
        title=f"Generated PDF dossier for {inv.id}",
        actor_email=current_user.email,
        investigation_id=inv.id,
        target_id=pdf_path.name,
        notify_level="success",
        notify_message=f"PDF report '{pdf_path.name}' is ready.",
    )
    return FileResponse(
        path=str(pdf_path),
        media_type="application/pdf",
        filename=pdf_path.name,
    )
