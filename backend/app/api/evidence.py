"""Evidence upload, inspection, preview, download, and SHA-256 integrity API routes."""

import json
from pathlib import Path
from typing import List, Optional
from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile, status
from fastapi.responses import FileResponse
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.auth.local_workspace import WorkspaceUser, get_current_user
from app.auth.ownership import get_owned_evidence, get_owned_investigation
from app.database import db_write_lock, get_db
from app.models.entities import (
    ConsistencyFinding,
    ECVEFinding,
    EntityResolutionCandidate,
    EvidenceFile,
    EvidenceGap,
    EvidenceProvenanceEvent,
    EvidenceRecord,
    ExtractedEntity,
    FindingGroup,
    InvestigationNarrative,
    ReadinessAssessment,
    TimelineEvent,
)
from app.schemas.schemas import (
    EvidenceFileResponse,
    EvidencePreviewResponse,
    EvidenceRecordResponse,
    IntegrityCheckResponse,
)
from app.services.activity_service import record_activity
from app.services.ingestion_service import ingest_evidence_bytes
from app.services.integrity_service import verify_evidence_integrity
from app.services.provenance_service import log_provenance_event

router = APIRouter(prefix="/api/evidence", tags=["Evidence"])


def _enrich_evidence(db: Session, ev: EvidenceFile) -> EvidenceFileResponse:
    rec_count = db.query(func.count(EvidenceRecord.id)).filter(EvidenceRecord.evidence_id == ev.id).scalar() or 0
    return EvidenceFileResponse(
        id=ev.id,
        owner_uid=ev.owner_uid,
        investigation_id=ev.investigation_id,
        original_filename=ev.original_filename,
        file_format=ev.file_format,
        mime_type=ev.mime_type,
        file_size=ev.file_size,
        sha256_hash=ev.sha256_hash,
        storage_mode=ev.storage_mode or "LOCAL",
        cloud_storage_path=ev.cloud_storage_path,
        processing_status=ev.processing_status,
        extraction_status=ev.extraction_status,
        metadata_json=ev.metadata_json or {},
        error_message=ev.error_message,
        uploaded_at=ev.uploaded_at,
        record_count=rec_count,
    )


@router.post("/upload", response_model=List[EvidenceFileResponse], status_code=status.HTTP_201_CREATED)
async def upload_evidence(
    investigation_id: str = Form(...),
    storage_mode: str = Form(default="LOCAL"),
    cloud_paths_json: Optional[str] = Form(default=None),
    files: List[UploadFile] = File(...),
    db: Session = Depends(get_db),
    current_user: WorkspaceUser = Depends(get_current_user),
):
    inv = get_owned_investigation(db, investigation_id, current_user.uid)
    if not files:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="At least one file must be uploaded.",
        )

    cloud_paths_map = {}
    if cloud_paths_json:
        try:
            cloud_paths_map = json.loads(cloud_paths_json) or {}
        except Exception:
            cloud_paths_map = {}

    uploaded_items: List[EvidenceFileResponse] = []
    for up_file in files:
        raw_bytes = await up_file.read()
        fname = up_file.filename or "evidence.txt"
        ev = ingest_evidence_bytes(
            db=db,
            investigation=inv,
            filename=fname,
            content_type=up_file.content_type or "application/octet-stream",
            raw_bytes=raw_bytes,
            owner_uid=current_user.uid,
            storage_mode=storage_mode.upper(),
            cloud_storage_path=cloud_paths_map.get(fname),
        )
        uploaded_items.append(_enrich_evidence(db, ev))

    record_activity(
        db,
        owner_uid=current_user.uid,
        event_type="EVIDENCE_UPLOADED",
        title=f"Ingested {len(uploaded_items)} evidence file(s) into {inv.id}",
        actor_email=current_user.email,
        investigation_id=inv.id,
        target_id=uploaded_items[0].id if uploaded_items else None,
        notify_level="success",
        notify_message=f"Evidence processing completed for {len(uploaded_items)} file(s) ({storage_mode.upper()} mode).",
    )
    return uploaded_items


@router.get("", response_model=List[EvidenceFileResponse])
def list_evidence(
    investigation_id: Optional[str] = Query(default=None),
    file_format: Optional[str] = Query(default=None),
    q: Optional[str] = Query(default=None),
    db: Session = Depends(get_db),
    current_user: WorkspaceUser = Depends(get_current_user),
):
    query = db.query(EvidenceFile).filter(EvidenceFile.owner_uid == current_user.uid)
    if investigation_id:
        get_owned_investigation(db, investigation_id, current_user.uid)
        query = query.filter(EvidenceFile.investigation_id == investigation_id)
    if file_format:
        query = query.filter(EvidenceFile.file_format == file_format.upper())
    if q:
        like_term = f"%{q.strip()}%"
        query = query.filter(
            EvidenceFile.original_filename.ilike(like_term)
            | EvidenceFile.extracted_text.ilike(like_term)
            | EvidenceFile.sha256_hash.ilike(like_term)
        )
    items = query.order_by(EvidenceFile.uploaded_at.desc()).all()
    return [_enrich_evidence(db, ev) for ev in items]


@router.get("/{evidence_id}", response_model=EvidenceFileResponse)
def get_evidence(
    evidence_id: str,
    db: Session = Depends(get_db),
    current_user: WorkspaceUser = Depends(get_current_user),
):
    ev = get_owned_evidence(db, evidence_id, current_user.uid)
    return _enrich_evidence(db, ev)


@router.get("/{evidence_id}/preview", response_model=EvidencePreviewResponse)
def preview_evidence(
    evidence_id: str,
    db: Session = Depends(get_db),
    current_user: WorkspaceUser = Depends(get_current_user),
):
    ev = get_owned_evidence(db, evidence_id, current_user.uid)
    records = (
        db.query(EvidenceRecord)
        .filter(EvidenceRecord.evidence_id == ev.id)
        .order_by(EvidenceRecord.record_index)
        .all()
    )
    return EvidencePreviewResponse(
        evidence=_enrich_evidence(db, ev),
        extracted_text=ev.extracted_text or "",
        records=[EvidenceRecordResponse.model_validate(r) for r in records],
    )


@router.get("/{evidence_id}/download")
def download_original_evidence(
    evidence_id: str,
    db: Session = Depends(get_db),
    current_user: WorkspaceUser = Depends(get_current_user),
):
    ev = get_owned_evidence(db, evidence_id, current_user.uid)
    orig_path = Path(ev.original_path)
    if orig_path.exists() and orig_path.is_file():
        return FileResponse(
            path=str(orig_path),
            media_type=ev.mime_type or "application/octet-stream",
            filename=ev.original_filename,
        )
    if ev.cloud_storage_path:
        from fastapi import Response
        from app.services.storage_service import fetch_object_bytes

        remote_bytes = fetch_object_bytes(ev.cloud_storage_path)
        if remote_bytes is not None:
            safe_disp_name = (ev.original_filename or "evidence").replace('"', "_")
            return Response(
                content=remote_bytes,
                media_type=ev.mime_type or "application/octet-stream",
                headers={"Content-Disposition": f'attachment; filename="{safe_disp_name}"'},
            )
    raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Original evidence copy missing in storage.")


@router.get("/{evidence_id}/integrity", response_model=IntegrityCheckResponse)
def check_evidence_integrity(
    evidence_id: str,
    db: Session = Depends(get_db),
    current_user: WorkspaceUser = Depends(get_current_user),
):
    ev = get_owned_evidence(db, evidence_id, current_user.uid)
    return IntegrityCheckResponse(**verify_evidence_integrity(ev))


@router.delete("/{evidence_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_evidence_item(
    evidence_id: str,
    db: Session = Depends(get_db),
    current_user: WorkspaceUser = Depends(get_current_user),
):
    """Delete an evidence file and purge derived findings/groups/gaps inside one transaction while preserving audit history."""
    with db_write_lock:
        ev = get_owned_evidence(db, evidence_id, current_user.uid)
        inv_id = ev.investigation_id
        fname = ev.original_filename
        paths_to_remove = [Path(p) for p in (ev.original_path, ev.working_path) if p]
        cloud_ref_to_remove = ev.cloud_storage_path

        # Remove derived records referencing deleted evidence_id across non-FK JSON/reference tables
        db.query(ConsistencyFinding).filter(
            ConsistencyFinding.investigation_id == inv_id,
            (ConsistencyFinding.record_a_evidence_id == evidence_id) | (ConsistencyFinding.record_b_evidence_id == evidence_id),
        ).delete(synchronize_session=False)

        for ecve in db.query(ECVEFinding).filter(ECVEFinding.investigation_id == inv_id).all():
            if evidence_id in (ecve.evidence_ids_json or []):
                db.delete(ecve)

        for grp in db.query(FindingGroup).filter(FindingGroup.investigation_id == inv_id).all():
            if evidence_id in (grp.supporting_evidence_ids_json or []):
                db.delete(grp)

        for gap in db.query(EvidenceGap).filter(EvidenceGap.investigation_id == inv_id).all():
            if any(sr.get("evidence_id") == evidence_id for sr in (gap.supporting_sources_json or [])):
                db.delete(gap)

        for cand in db.query(EntityResolutionCandidate).filter(EntityResolutionCandidate.investigation_id == inv_id).all():
            if any(sr.get("evidence_id") == evidence_id for sr in (cand.source_records_json or [])):
                db.delete(cand)

        # Detach FK on provenance events so historical provenance rows survive file deletion
        for prov in db.query(EvidenceProvenanceEvent).filter(EvidenceProvenanceEvent.evidence_id == evidence_id).all():
            details = dict(prov.details_json or {})
            details.setdefault("evidence_id", evidence_id)
            prov.details_json = details
            prov.evidence_id = None

        db.query(TimelineEvent).filter(TimelineEvent.evidence_id == evidence_id).delete(synchronize_session=False)
        db.query(ExtractedEntity).filter(ExtractedEntity.evidence_id == evidence_id).delete(synchronize_session=False)
        db.query(EvidenceRecord).filter(EvidenceRecord.evidence_id == evidence_id).delete(synchronize_session=False)
        db.query(InvestigationNarrative).filter(InvestigationNarrative.investigation_id == inv_id).delete(synchronize_session=False)
        db.query(ReadinessAssessment).filter(ReadinessAssessment.investigation_id == inv_id).delete(synchronize_session=False)

        db.expire(ev, ["entities", "records"])
        db.delete(ev)
        log_provenance_event(
            db,
            investigation_id=inv_id,
            owner_uid=current_user.uid,
            evidence_id=None,
            action_type="EVIDENCE_DELETED",
            title=f"Deleted evidence file {fname} ({evidence_id}) and cleared derived findings",
            actor=current_user.name if current_user.name != "Lead Investigator" else current_user.email,
            integrity_status="REMOVED",
            details={"deleted_evidence_id": evidence_id, "filename": fname},
        )
        db.commit()

        # Unlink disk copies and durable remote objects only after the DB transaction commits cleanly
        for p in paths_to_remove:
            if p.exists():
                p.unlink(missing_ok=True)
        if cloud_ref_to_remove:
            from app.services.storage_service import delete_object_pair

            delete_object_pair(cloud_ref_to_remove)

        record_activity(
            db,
            owner_uid=current_user.uid,
            event_type="EVIDENCE_DELETED",
            title=f"Deleted evidence {fname} from {inv_id}",
            actor_email=current_user.email,
            investigation_id=inv_id,
            target_id=evidence_id,
        )
        return None
