"""PDF Report Generation & Structured Analysis Export API routes."""

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import FileResponse, JSONResponse
from sqlalchemy.orm import Session

from app.auth.local_workspace import WorkspaceUser, get_current_user
from app.auth.ownership import get_owned_investigation
from app.config import settings
from app.database import get_db
from app.models.entities import InvestigationNarrative, EvidenceFile
from app.services.activity_service import record_activity
from app.services.quota_service import reserve_report_quota, workspace_operation
from app.services.report_service import generate_investigation_pdf
from app.services.structured_report_builder import export_series_csv
from app.utils.security import resolve_safe_path

router = APIRouter(prefix="/api/reports", tags=["Reports"])


@router.get("/{investigation_id}/ipdr-source/{evidence_id}.csv")
def download_ipdr_source(investigation_id: str, evidence_id: str,
                         db: Session = Depends(get_db),
                         current_user: WorkspaceUser = Depends(get_current_user)):
    get_owned_investigation(db, investigation_id, current_user.uid)
    evidence = db.query(EvidenceFile).filter_by(id=evidence_id, investigation_id=investigation_id).first()
    if evidence is None or not (evidence.metadata_json or {}).get("is_ipdr"):
        raise HTTPException(status_code=404, detail="IPDR source not found")
    return FileResponse(path=evidence.original_path, media_type="text/csv", filename=evidence.original_filename)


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
        if settings.historical_case_linking_enabled and current_user.account_type != "guest":
            from app.services.historical_links import append_report_links
            append_report_links(db, inv, pdf_path)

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


@router.get("/{investigation_id}/results.json")
def export_results_json(
    investigation_id: str,
    db: Session = Depends(get_db),
    current_user: WorkspaceUser = Depends(get_current_user),
):
    """Export machine-readable structured analysis findings for evaluation & CI (WI-15)."""
    get_owned_investigation(db, investigation_id, current_user.uid)
    narrative = (
        db.query(InvestigationNarrative)
        .filter(InvestigationNarrative.investigation_id == investigation_id)
        .first()
    )
    sa = (narrative.sections_json or {}).get("structured_analysis") if narrative else None
    if not sa:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No structured-log analysis results found for this investigation. Run analysis first.",
        )
    return JSONResponse(content=sa)


@router.get("/{investigation_id}/series.csv")
def export_series_members_csv(
    investigation_id: str,
    db: Session = Depends(get_db),
    current_user: WorkspaceUser = Depends(get_current_user),
):
    """Download companion CSV mapping every aggregated series row to its member event IDs (WI-13)."""
    get_owned_investigation(db, investigation_id, current_user.uid)
    narrative = (
        db.query(InvestigationNarrative)
        .filter(InvestigationNarrative.investigation_id == investigation_id)
        .first()
    )
    sa = (narrative.sections_json or {}).get("structured_analysis") if narrative else None
    if not sa:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No structured-log series aggregations found for this investigation.",
        )
    settings.reports_dir.mkdir(parents=True, exist_ok=True)
    csv_path = resolve_safe_path(settings.reports_dir, f"TraceMind_Series_{investigation_id}.csv")
    export_series_csv(csv_path, sa.get("series_aggregations", []))
    return FileResponse(path=str(csv_path), media_type="text/csv", filename=csv_path.name)

@router.get("/{investigation_id}/outline")
def report_outline(investigation_id: str, db: Session = Depends(get_db),
                   current_user: WorkspaceUser = Depends(get_current_user)):
    from app.services.structured_report_builder import STRUCTURED_OUTLINE
    from app.services.report_service import LEGACY_OUTLINE
    get_owned_investigation(db, investigation_id, current_user.uid)
    narrative = db.query(InvestigationNarrative).filter_by(investigation_id=investigation_id).first()
    if narrative and (narrative.sections_json or {}).get("ipdr_analysis"):
        return {"sections": ["Summary", "Data quality", "Traffic overview", "Applications and RAT",
                             "Priority leads", "Flagged subscriber profiles", "Attribution lookups",
                             "Gaps and next requests", "Method and limits"]}
    structured = narrative and (narrative.sections_json or {}).get("structured_analysis")
    return {"sections": STRUCTURED_OUTLINE if structured else LEGACY_OUTLINE}
