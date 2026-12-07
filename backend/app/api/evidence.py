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
from app.database import get_db
from app.models.entities import EvidenceFile, EvidenceRecord
from app.schemas.schemas import (
    EvidenceFileResponse,
    EvidencePreviewResponse,
    EvidenceRecordResponse,
    IntegrityCheckResponse,
)
from app.services.activity_service import record_activity
from app.services.ingestion_service import ingest_evidence_bytes
from app.services.integrity_service import verify_evidence_integrity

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
    if not orig_path.exists():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Original evidence copy missing on disk.")
    return FileResponse(
        path=str(orig_path),
        media_type=ev.mime_type or "application/octet-stream",
        filename=ev.original_filename,
    )


@router.get("/{evidence_id}/integrity", response_model=IntegrityCheckResponse)
def check_evidence_integrity(
    evidence_id: str,
    db: Session = Depends(get_db),
    current_user: WorkspaceUser = Depends(get_current_user),
):
    ev = get_owned_evidence(db, evidence_id, current_user.uid)
    return IntegrityCheckResponse(**verify_evidence_integrity(ev))
