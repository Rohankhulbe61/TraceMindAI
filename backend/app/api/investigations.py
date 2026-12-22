"""Investigation CRUD and lifecycle API routes for the local investigator workspace."""

import logging
from pathlib import Path
import shutil
from typing import List, Optional
from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.auth.local_workspace import WorkspaceUser, get_current_user
from app.auth.ownership import ensure_vercel_demo_if_empty, get_owned_investigation
from app.config import settings
from app.database import get_db
from app.models.entities import (
    ArchiveStagingSession,
    ECVEFinding,
    EvidenceFile,
    EvidenceRecord,
    Investigation,
    TranscriptionJob,
)
from app.schemas.schemas import (
    InvestigationCreate,
    InvestigationResponse,
    InvestigationUpdate,
)
from app.services.activity_service import record_activity
from app.services.quota_service import (
    enforce_investigation_creation_quota,
    guard_evidence_mutation,
    workspace_operation,
)
from app.services.storage_service import (
    assert_owned_object,
    delete_object_pair,
    delete_staging_object,
    sanitize_owner_segment,
)
from app.utils.security import generate_id

logger = logging.getLogger(__name__)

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
        count_for(ECVEFinding, func.coalesce(ECVEFinding.score_breakdown_json["label"].as_string(), "") != "explained"),
        count_for(ECVEFinding, ECVEFinding.review_status == "PENDING",
                  func.coalesce(ECVEFinding.score_breakdown_json["label"].as_string(), "") != "explained"),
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
    with workspace_operation(db, current_user, "DELETE_INVESTIGATION", investigation_id):
        inv = get_owned_investigation(db, investigation_id, current_user.uid)
        guard_evidence_mutation(db, current_user, inv.id)
        inv_title = inv.title

        ev_files = (
            db.query(EvidenceFile)
            .filter(EvidenceFile.investigation_id == inv.id, EvidenceFile.owner_uid == current_user.uid)
            .all()
        )
        staging_sessions = (
            db.query(ArchiveStagingSession)
            .filter(ArchiveStagingSession.investigation_id == inv.id, ArchiveStagingSession.owner_uid == current_user.uid)
            .all()
        )
        cloud_ev_refs = [ev.cloud_storage_path for ev in ev_files if ev.cloud_storage_path]
        disk_ev_paths = [p for ev in ev_files for p in (ev.original_path, ev.working_path) if p]
        staging_refs = [(s.storage_ref, s.storage_backend, s.expires_at) for s in staging_sessions if s.storage_ref]
        staging_dirs = [s.local_stage_dir for s in staging_sessions if s.local_stage_dir]
        from types import SimpleNamespace
        from app.services.transcription_service import remove_media
        transcription_media = [
            SimpleNamespace(id=j.id, extension=j.extension, storage_ref=j.storage_ref,
                            owner_uid=j.owner_uid, investigation_id=j.investigation_id,
                            preview_ref=j.preview_ref, has_preview=j.has_preview)
            for j in db.query(TranscriptionJob).filter_by(investigation_id=inv.id, owner_uid=current_user.uid).all()
        ]

        from datetime import datetime, timezone

        now_utc = datetime.now(timezone.utc)
        has_live_capability = any(
            backend == "supabase" and ((exp.replace(tzinfo=timezone.utc) if (exp and exp.tzinfo is None) else exp) > now_utc)
            for _, backend, exp in staging_refs
        )
        if has_live_capability:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="An archive upload capability is still active for this investigation. Wait for it to expire before deleting.",
            )

        db.delete(inv)
        db.commit()

        for media in transcription_media:
            try:
                remove_media(media)
            except Exception as exc:
                logger.warning("Failed to remove transcription media for %s: %s", investigation_id, type(exc).__name__)

        # Remove backing files and durable cloud objects only after DB commit succeeds
        owner_seg = sanitize_owner_segment(current_user.uid)
        for ref in cloud_ev_refs:
            try:
                assert_owned_object(ref, current_user.uid, investigation_id, "originals")
                delete_object_pair(ref)
            except Exception as exc:
                logger.warning("Failed to delete cloud evidence object for %s: %s", investigation_id, type(exc).__name__)
        for raw_path in disk_ev_paths:
            try:
                p = Path(raw_path).resolve()
                if any(p.is_relative_to(b.resolve() / owner_seg) for b in (settings.originals_dir, settings.working_dir)):
                    if p.exists() and p.is_file():
                        p.unlink(missing_ok=True)
            except Exception:
                pass
        for ref, backend, exp in staging_refs:
            exp_utc = exp.replace(tzinfo=timezone.utc) if (exp and exp.tzinfo is None) else exp
            if backend == "supabase" and exp_utc and exp_utc > now_utc:
                continue
            try:
                assert_owned_object(ref, current_user.uid, investigation_id, "staging_archives")
                delete_staging_object(ref)
            except Exception as exc:
                logger.warning("Failed to delete staging object for %s: %s", investigation_id, type(exc).__name__)
        for raw_dir in staging_dirs:
            try:
                sp = Path(raw_dir).resolve()
                if sp.is_relative_to(settings.archive_staging_dir.resolve() / owner_seg) and sp.exists():
                    shutil.rmtree(sp, ignore_errors=True)
            except Exception:
                pass
        for rep_path in settings.reports_dir.glob(f"TraceMind_Report_{investigation_id}_*.pdf"):
            try:
                rep_path.unlink(missing_ok=True)
            except OSError:
                pass

    record_activity(
        db,
        owner_uid=current_user.uid,
        event_type="INVESTIGATION_DELETED",
        title=f"Deleted investigation {investigation_id} ({inv_title})",
        actor_email=current_user.email,
        target_id=investigation_id,
    )
    return None
