"""Evidence upload, inspection, preview, download, and SHA-256 integrity API routes."""

import logging
from app.config import settings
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
    ArchiveCleanupResponse,
    ArchiveImportRequest,
    ArchiveImportResponse,
    ArchivePreviewResponse,
    ArchivePreviewStagedRequest,
    ArchiveUploadSessionRequest,
    ArchiveUploadSessionResponse,
    EvidenceFileResponse,
    EvidencePreviewResponse,
    EvidenceRecordResponse,
    IntegrityCheckResponse,
)
from app.services.activity_service import record_activity
from app.services.archive_service import (
    cancel_archive_preview,
    cleanup_expired_staging_sessions,
    create_archive_upload_session,
    import_zip_archive,
    preview_staged_zip_archive,
    preview_zip_archive,
)
from app.services.ingestion_service import ingest_evidence_bytes
from app.services.integrity_service import verify_evidence_integrity
from app.services.interactive_guard import invalidate_investigation_cache
from app.services.provenance_service import log_provenance_event
from app.services.quota_service import (
    check_guest_feature_enabled,
    enforce_upload_quota,
    guard_evidence_mutation,
    get_effective_limits,
    workspace_operation,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/evidence", tags=["Evidence"])


def _enrich_evidence(db: Session, ev: EvidenceFile, rec_count: Optional[int] = None) -> EvidenceFileResponse:
    if rec_count is None:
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
        is_archive_container=bool(getattr(ev, "is_archive_container", False)),
        parent_archive_id=getattr(ev, "parent_archive_id", None),
        parent_archive_sha256=getattr(ev, "parent_archive_sha256", None),
        archive_relative_path=getattr(ev, "archive_relative_path", None),
        extracted_at=getattr(ev, "extracted_at", None),
        processing_status=ev.processing_status,
        extraction_status=ev.extraction_status,
        metadata_json=ev.metadata_json or {},
        error_message=ev.error_message,
        uploaded_at=ev.uploaded_at,
        record_count=rec_count,
    )


def _enrich_evidence_list(db: Session, items: List[EvidenceFile]) -> List[EvidenceFileResponse]:
    if not items:
        return []
    ev_ids = [ev.id for ev in items]
    counts = dict(
        db.query(EvidenceRecord.evidence_id, func.count(EvidenceRecord.id))
        .filter(EvidenceRecord.evidence_id.in_(ev_ids))
        .group_by(EvidenceRecord.evidence_id)
        .all()
    )
    return [_enrich_evidence(db, ev, rec_count=int(counts.get(ev.id, 0))) for ev in items]


@router.post("/upload", response_model=List[EvidenceFileResponse], status_code=status.HTTP_201_CREATED)
async def upload_evidence(
    investigation_id: str = Form(...),
    storage_mode: str = Form(default="LOCAL"),
    cloud_paths_json: Optional[str] = Form(default=None),
    files: List[UploadFile] = File(...),
    db: Session = Depends(get_db),
    current_user: WorkspaceUser = Depends(get_current_user),
    require_cdr: bool = Form(default=False),
):
    inv = get_owned_investigation(db, investigation_id, current_user.uid)
    check_guest_feature_enabled(current_user, "uploads")
    if not files:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="At least one file must be uploaded.",
        )

    limits = get_effective_limits(current_user.account_type)
    max_file_bytes = int(limits["max_file_size_bytes"])
    file_payloads: List[tuple[UploadFile, bytes]] = []
    total_bytes = 0
    if len(files) > limits["max_files_per_investigation"]:
        raise HTTPException(413, "Too many files in one upload.")
    for up_file in files:
        raw_bytes = await up_file.read(max_file_bytes + 1)
        if len(raw_bytes) > max_file_bytes:
            raise HTTPException(
                status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                detail=f"File '{up_file.filename or 'evidence'}' exceeds maximum allowed size of {limits['max_file_size_mb']} MB.",
            )
        total_bytes += len(raw_bytes)
        if total_bytes > settings.max_request_mb * 1024**2:
            raise HTTPException(413, "Upload request too large.")
        file_payloads.append((up_file, raw_bytes))

    with workspace_operation(db, current_user, "UPLOAD", inv.id):
        enforce_upload_quota(db, current_user, inv.id, len(file_payloads), total_bytes)

        ingested: List[EvidenceFile] = []
        created_cloud_refs: List[str] = []
        created_disk_paths: List[Path] = []
        try:
            for up_file, raw_bytes in file_payloads:
                fname = up_file.filename or "evidence.txt"
                if require_cdr and Path(fname).suffix.lower() != ".csv":
                    raise HTTPException(422, "Select a CDR CSV file.")
                ev = ingest_evidence_bytes(
                    db=db,
                    investigation=inv,
                    filename=fname,
                    content_type=up_file.content_type or "application/octet-stream",
                    raw_bytes=raw_bytes,
                    owner_uid=current_user.uid,
                    storage_mode=storage_mode.upper(),
                    auto_commit=False,
                    created_cloud_refs=created_cloud_refs,
                    created_disk_paths=created_disk_paths,
                    max_file_size_bytes=max_file_bytes,
                )
                if require_cdr and not (ev.metadata_json or {}).get("is_cdr"):
                    detail = "Expected a UTF-8 CDR CSV with caller, callee, timestamp and duration_sec columns."
                    if ev.error_message:
                        detail = "CDR extraction failed. Check CSV formatting and the 100,000-row limit."
                    raise HTTPException(422, detail)
                ingested.append(ev)

            invalidate_investigation_cache(db, inv.id)
            record_activity(
                db,
                owner_uid=current_user.uid,
                event_type="EVIDENCE_UPLOADED",
                title=f"Ingested {len(ingested)} evidence file(s) into {inv.id}",
                actor_email=current_user.email,
                investigation_id=inv.id,
                target_id=ingested[0].id if ingested else None,
                notify_level="success",
                notify_message=f"Evidence processing completed for {len(ingested)} file(s) ({storage_mode.upper()} mode).",
            )
            return _enrich_evidence_list(db, ingested)
        except Exception:
            db.rollback()
            from app.services.storage_service import delete_object_pair

            for ref in created_cloud_refs:
                try:
                    delete_object_pair(ref)
                except Exception:
                    logger.warning("Failed to clean up orphaned cloud object after upload rollback.")
            for p in created_disk_paths:
                try:
                    p.unlink(missing_ok=True)
                except OSError:
                    pass
            raise


@router.post("/archive/upload-session", response_model=ArchiveUploadSessionResponse)
def authorize_archive_upload_session(
    payload: ArchiveUploadSessionRequest,
    db: Session = Depends(get_db),
    current_user: WorkspaceUser = Depends(get_current_user),
):
    inv = get_owned_investigation(db, payload.investigation_id, current_user.uid)
    check_guest_feature_enabled(current_user, "uploads")
    limits = get_effective_limits(current_user.account_type)
    with workspace_operation(db, current_user, "ARCHIVE_SESSION", inv.id):
        enforce_upload_quota(db, current_user, inv.id, 1,
            limits["max_archive_compressed_bytes"] if settings.active_object_storage_backend == "supabase" else payload.file_size)
        session_info = create_archive_upload_session(
            db=db,
            investigation=inv,
            filename=payload.filename,
            file_size=payload.file_size,
            content_type=payload.content_type,
            owner_uid=current_user.uid,
            max_compressed_bytes=limits["max_archive_compressed_bytes"],
        )
    return ArchiveUploadSessionResponse(**session_info)


@router.post("/archive/preview-staged", response_model=ArchivePreviewResponse)
def preview_direct_staged_archive(
    payload: ArchivePreviewStagedRequest,
    db: Session = Depends(get_db),
    current_user: WorkspaceUser = Depends(get_current_user),
):
    inv = get_owned_investigation(db, payload.investigation_id, current_user.uid)
    check_guest_feature_enabled(current_user, "uploads")
    limits = get_effective_limits(current_user.account_type)
    with workspace_operation(db, current_user, "ARCHIVE_PREVIEW", inv.id):
        preview = preview_staged_zip_archive(
            db=db,
            investigation=inv,
            staging_id=payload.staging_id,
            owner_uid=current_user.uid,
            max_compressed_bytes=limits["max_archive_compressed_bytes"],
            max_uncompressed_bytes=limits["max_archive_extracted_size_bytes"],
            max_file_count=limits["max_archive_files"],
            max_single_file_bytes=limits["max_file_size_bytes"],
        )
    return ArchivePreviewResponse(**preview)


@router.post("/archive/cleanup", response_model=ArchiveCleanupResponse)
def run_archive_staging_cleanup(
    db: Session = Depends(get_db),
    current_user: WorkspaceUser = Depends(get_current_user),
):
    stats = cleanup_expired_staging_sessions(db, owner_uid=current_user.uid)
    return ArchiveCleanupResponse(**stats)


@router.post("/archive/preview", response_model=ArchivePreviewResponse)
async def preview_archive_upload(
    investigation_id: str = Form(...),
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    current_user: WorkspaceUser = Depends(get_current_user),
):
    inv = get_owned_investigation(db, investigation_id, current_user.uid)
    check_guest_feature_enabled(current_user, "uploads")
    limits = get_effective_limits(current_user.account_type)
    raw_bytes = await file.read(limits["max_archive_compressed_bytes"] + 1)
    with workspace_operation(db, current_user, "ARCHIVE_PREVIEW", inv.id):
        enforce_upload_quota(db, current_user, inv.id, 1, len(raw_bytes))
        preview = preview_zip_archive(
            db=db,
            investigation=inv,
            filename=file.filename or "evidence_archive.zip",
            content_type=file.content_type or "application/zip",
            raw_bytes=raw_bytes,
            owner_uid=current_user.uid,
            max_compressed_bytes=limits["max_archive_compressed_bytes"],
            max_uncompressed_bytes=limits["max_archive_extracted_size_bytes"],
            max_file_count=limits["max_archive_files"],
            max_single_file_bytes=limits["max_file_size_bytes"],
        )
    return ArchivePreviewResponse(**preview)


@router.post("/archive/import", response_model=ArchiveImportResponse, status_code=status.HTTP_201_CREATED)
def confirm_archive_import(
    payload: ArchiveImportRequest,
    db: Session = Depends(get_db),
    current_user: WorkspaceUser = Depends(get_current_user),
):
    with workspace_operation(db, current_user, "ARCHIVE_IMPORT", payload.investigation_id), db_write_lock:
        inv = get_owned_investigation(db, payload.investigation_id, current_user.uid)
        check_guest_feature_enabled(current_user, "uploads")
        limits = get_effective_limits(current_user.account_type)
        result = import_zip_archive(
            db=db,
            investigation=inv,
            preview_token=payload.preview_token,
            selected_paths=payload.selected_paths,
            owner_uid=current_user.uid,
            storage_mode=payload.storage_mode.upper(),
            enrich_fn=_enrich_evidence,
            max_compressed_bytes=limits["max_archive_compressed_bytes"],
            max_uncompressed_bytes=limits["max_archive_extracted_size_bytes"],
            max_file_count=limits["max_archive_files"],
            max_single_file_bytes=limits["max_file_size_bytes"],
            before_register_fn=lambda cnt, total_sz: enforce_upload_quota(
                db, current_user, inv.id, cnt + 1, total_sz, replacing_stage=payload.preview_token
            ),
        )
        record_activity(
            db,
            owner_uid=current_user.uid,
            event_type="ARCHIVE_IMPORTED",
            title=f"Imported {result['imported_count']} evidence file(s) from archive '{result['archive_evidence'].original_filename}' into {inv.id}",
            actor_email=current_user.email,
            investigation_id=inv.id,
            target_id=result["archive_evidence"].id,
            notify_level="success" if result["failed_count"] == 0 else "warning",
            notify_message=(
                f"Archive import complete: {result['imported_count']} imported, "
                f"{result['skipped_count']} skipped, {result['duplicate_count']} duplicate(s), "
                f"{result['failed_count']} failed."
            ),
        )
        return ArchiveImportResponse(**result)


@router.delete("/archive/preview/{investigation_id}/{preview_token}", status_code=status.HTTP_204_NO_CONTENT)
def discard_archive_preview(
    investigation_id: str,
    preview_token: str,
    db: Session = Depends(get_db),
    current_user: WorkspaceUser = Depends(get_current_user),
):
    inv = get_owned_investigation(db, investigation_id, current_user.uid)
    cancel_archive_preview(db, inv.id, preview_token, current_user.uid)
    return None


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
    return _enrich_evidence_list(db, items)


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
    with workspace_operation(db, current_user, "DELETE_EVIDENCE"), db_write_lock:
        ev = get_owned_evidence(db, evidence_id, current_user.uid)
        inv_id = ev.investigation_id
        guard_evidence_mutation(db, current_user, inv_id)
        fname = ev.original_filename
        is_container = bool(getattr(ev, "is_archive_container", False))
        paths_to_remove = [Path(p) for p in (ev.original_path, ev.working_path) if p]
        cloud_ref_to_remove = ev.cloud_storage_path

        # Preserving extracted child evidence & provenance when deleting a parent archive container
        if is_container:
            child_files = (
                db.query(EvidenceFile)
                .filter(EvidenceFile.investigation_id == inv_id, EvidenceFile.parent_archive_id == evidence_id)
                .all()
            )
            for child in child_files:
                child.metadata_json = {
                    **(child.metadata_json or {}),
                    "parent_archive_deleted": True,
                    "parent_archive_filename": fname,
                }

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
        invalidate_investigation_cache(db, inv_id)

        db.expire(ev, ["entities", "records"])
        db.delete(ev)
        log_provenance_event(
            db,
            investigation_id=inv_id,
            owner_uid=current_user.uid,
            evidence_id=None,
            action_type="ARCHIVE_CONTAINER_DELETED" if is_container else "EVIDENCE_DELETED",
            title=(
                f"Deleted archive container {fname} ({evidence_id}); extracted child evidence preserved"
                if is_container
                else f"Deleted evidence file {fname} ({evidence_id}) and cleared derived findings"
            ),
            actor=current_user.name if current_user.name != "Lead Investigator" else current_user.email,
            integrity_status="REMOVED",
            details={"deleted_evidence_id": evidence_id, "filename": fname, "is_archive_container": is_container},
        )
        db.commit()

        # Unlink disk copies and durable remote objects only after the DB transaction commits cleanly
        for p in paths_to_remove:
            if p.exists():
                p.unlink(missing_ok=True)
        if cloud_ref_to_remove:
            from app.services.storage_service import delete_object_pair

            try:
                delete_object_pair(cloud_ref_to_remove)
            except Exception as exc:
                logger.warning("Failed to delete cloud object for evidence %s: %s", evidence_id, type(exc).__name__)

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
