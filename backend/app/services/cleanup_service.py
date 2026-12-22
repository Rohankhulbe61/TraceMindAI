"""Safe, idempotent cleanup service for expired or user-deleted guest workspaces."""

from datetime import datetime, timedelta, timezone
import logging
from pathlib import Path
import shutil
from typing import Any, Dict, List, Optional

import httpx
from sqlalchemy.orm import Session

from app.auth.supabase_auth import LEGACY_LOCAL_UID
from app.config import settings
from app.models.entities import (
    ActivityEvent,
    AnalysisJob,
    ArchiveStagingSession,
    CleanupAuditLog,
    EvidenceFile,
    GuestWorkspace,
    Investigation,
    NotificationItem,
    QuotaReservation,
    TranscriptionJob,
    UserProfile,
    WorkspaceMember,
    WorkspaceOperation,
)
from app.services.quota_service import acquire_guard
from app.services.storage_service import delete_object_pair, delete_staging_object, sanitize_owner_segment
from app.utils.security import generate_id, resolve_safe_path

logger = logging.getLogger(__name__)


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _as_utc(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _is_protected_permanent_account(db: Session, uid: str) -> bool:
    if not uid or uid == LEGACY_LOCAL_UID:
        return True
    if uid in settings.allowed_user_id_set:
        return True
    member = db.query(WorkspaceMember).filter(WorkspaceMember.uid == uid).first()
    if member is not None:
        return True
    prof = db.query(UserProfile).filter(UserProfile.uid == uid).first()
    if prof is not None and prof.account_type != "guest":
        return True
    gw = db.query(GuestWorkspace).filter(GuestWorkspace.uid == uid).first()
    if gw is not None and gw.status == "CONVERTED":
        return True
    return False


def _is_strictly_anonymous_auth_user(user_data: Dict[str, Any]) -> bool:
    """Confirm no signs of anonymous-to-permanent account conversion exist on the Supabase user object."""
    if user_data.get("is_anonymous") is not True:
        return False
    if str(user_data.get("email") or "").strip():
        return False
    if str(user_data.get("phone") or "").strip():
        return False
    if user_data.get("email_confirmed_at") or user_data.get("phone_confirmed_at"):
        return False
    identities = user_data.get("identities") or []
    for ident in identities:
        if isinstance(ident, dict) and str(ident.get("provider") or "").lower() not in {"", "anonymous"}:
            return False
    return True


def _verify_cleanup_identity(uid: str) -> bool:
    """Refuse storage deletion when Auth reports conversion or cannot confirm identity."""
    key = settings.supabase_service_role_key.strip()
    if not key:
        return not settings.is_postgres and settings.env == "development"
    headers = {"apikey": key}
    if not key.startswith("sb_secret_"):
        headers["Authorization"] = f"Bearer {key}"
    try:
        with httpx.Client(timeout=10) as client:
            response = client.get(f"{settings.normalized_supabase_url}/auth/v1/admin/users/{uid}", headers=headers)
            if response.status_code == 404:
                return True
            return response.status_code == 200 and _is_strictly_anonymous_auth_user(response.json() or {})
    except (httpx.HTTPError, ValueError):
        return False


def _delete_supabase_anonymous_user(uid: str) -> bool:
    """Safely delete an expired anonymous user from Supabase Auth if explicitly opted in.

    Supabase Auth Admin API has no atomic delete-if-anonymous endpoint, so this requires
    TRACEMIND_ALLOW_AUTH_USER_DELETION=true (confirming anonymous conversion is disabled
    or suspended during cleanup) plus strict identity verification.
    """
    if not settings.allow_auth_user_deletion:
        logger.warning(
            "Skipping Supabase Auth user deletion for %s: TRACEMIND_ALLOW_AUTH_USER_DELETION is false.",
            uid,
        )
        return False
    base_url = settings.normalized_supabase_url
    srv_key = (settings.supabase_service_role_key or "").strip()
    if not base_url or not srv_key:
        return False

    headers = {"apikey": srv_key}
    if not srv_key.startswith("sb_secret_"):
        headers["Authorization"] = f"Bearer {srv_key}"

    try:
        with httpx.Client(timeout=10.0) as client:
            get_resp = client.get(f"{base_url}/auth/v1/admin/users/{uid}", headers=headers)
            if get_resp.status_code == 404:
                return True
            if get_resp.status_code != 200:
                return False
            user_data = get_resp.json() or {}
            if not _is_strictly_anonymous_auth_user(user_data):
                logger.warning("Refusing to delete non-anonymous or converted Supabase user %s during guest cleanup.", uid)
                return False
            del_resp = client.delete(f"{base_url}/auth/v1/admin/users/{uid}", headers=headers)
            return del_resp.status_code in (200, 204, 404)
    except Exception as exc:
        logger.warning("Supabase anonymous user deletion skipped for %s: %s", uid, exc)
        return False


def cleanup_guest_workspace(
    db: Session,
    uid: str,
    *,
    dry_run: bool = False,
    delete_auth_user: bool = False,
    reason: str = "EXPIRED",
) -> Dict[str, Any]:
    """Idempotently clean up one guest workspace's investigations, files, storage, and DB state."""
    acquire_guard(db, "analysis")
    acquire_guard(db, f"ws:{uid}")
    acquire_guard(db, "storage")
    acquire_guard(db, "reports")
    if _is_protected_permanent_account(db, uid):
        raise ValueError(f"Refusing cleanup: '{uid}' is a protected or permanent workspace.")

    gw = db.query(GuestWorkspace).filter(GuestWorkspace.uid == uid).first()
    if gw is None:
        raise ValueError("Guest workspace record required for cleanup.")
    if reason != "USER_DELETED" and gw.status == "ACTIVE" and _as_utc(gw.expires_at) > _utcnow():
        raise ValueError("Active guest workspace is ineligible for cleanup.")
    if gw.status == "DELETED":
        if delete_auth_user and not dry_run:
            _delete_supabase_anonymous_user(uid)
        return {
            "uid": uid,
            "status": "ALREADY_DELETED",
            "dry_run": dry_run,
            "items_removed": {},
        }

    if not _verify_cleanup_identity(uid):
        return {"uid": uid, "status": "PARTIAL_FAILURE", "dry_run": dry_run,
                "items_removed": {}, "errors": ["Auth identity could not be confirmed anonymous."]}

    now = _utcnow()
    # Never delete while an ML analysis job is actively RUNNING for this workspace
    running_jobs = (
        db.query(AnalysisJob)
        .filter(AnalysisJob.owner_uid == uid, AnalysisJob.status == "RUNNING")
        .count()
    )
    running_jobs += db.query(TranscriptionJob).filter_by(owner_uid=uid, status="RUNNING").count()
    if running_jobs > 0:
        return {
            "uid": uid,
            "status": "SKIPPED_ACTIVE_JOB",
            "dry_run": dry_run,
            "items_removed": {"running_jobs": running_jobs},
        }

    # Never delete while an upload, archive import, report export, or delete operation holds a lease
    active_ops = (
        db.query(WorkspaceOperation)
        .filter(WorkspaceOperation.owner_uid == uid, WorkspaceOperation.expires_at > now)
        .count()
    )
    if active_ops > 0:
        return {
            "uid": uid,
            "status": "SKIPPED_ACTIVE_OPERATION",
            "dry_run": dry_run,
            "items_removed": {"active_operations": active_ops},
        }

    live_capabilities = db.query(ArchiveStagingSession).filter(
        ArchiveStagingSession.owner_uid == uid, ArchiveStagingSession.storage_backend == "supabase",
        ArchiveStagingSession.expires_at > now).count()
    if live_capabilities:
        return {"uid": uid, "status": "SKIPPED_ACTIVE_JOB", "dry_run": dry_run,
                "items_removed": {"live_upload_capabilities": live_capabilities}}
    investigations = db.query(Investigation).filter(Investigation.owner_uid == uid).all()
    inv_ids = [inv.id for inv in investigations]
    ev_files = db.query(EvidenceFile).filter(EvidenceFile.owner_uid == uid).all()
    transcription_jobs = db.query(TranscriptionJob).filter_by(owner_uid=uid).all()
    staging_sessions = db.query(ArchiveStagingSession).filter(ArchiveStagingSession.owner_uid == uid).all()

    summary: Dict[str, Any] = {
        "investigations": len(investigations),
        "evidence_files": len(ev_files),
        "staging_sessions": len(staging_sessions),
        "cloud_objects_deleted": 0,
        "disk_files_deleted": 0,
        "auth_user_deleted": False,
    }

    if dry_run:
        audit = CleanupAuditLog(
            id=generate_id("CLN"),
            target_uid=uid,
            action=f"DRY_RUN_{reason}",
            dry_run=True,
            status="SIMULATED",
            items_removed_json=summary,
        )
        db.add(audit)
        db.commit()
        return {"uid": uid, "status": "DRY_RUN", "dry_run": True, "items_removed": summary}

    # Commit the DELETING tombstone before storage I/O. Admissions and operations recheck this state.
    gw.status = "DELETING"
    db.query(TranscriptionJob).filter_by(owner_uid=uid, status="QUEUED").update(
        {"status": "FAILED", "error": "Workspace is being deleted."}, synchronize_session=False)
    for job in db.query(AnalysisJob).filter_by(owner_uid=uid, status="QUEUED").all():
        job.status = job.stage = "CANCELLED"
        job.completed_at = _utcnow()
        db.query(QuotaReservation).filter_by(job_id=job.id).update({"status": "RELEASED"})
    db.commit()
    errors: List[str] = []
    from app.services.transcription_service import remove_media
    for job in transcription_jobs:
        try:
            remove_media(job)
        except Exception as exc:
            errors.append(f"transcription:{job.id}:{type(exc).__name__}")
    # 1. Remove durable cloud objects & staging objects first
    for ev in ev_files:
        if ev.cloud_storage_path:
            try:
                from app.services.storage_service import assert_owned_object
                assert_owned_object(ev.cloud_storage_path, uid, ev.investigation_id, "originals")
                delete_object_pair(ev.cloud_storage_path)
                summary["cloud_objects_deleted"] += 1
            except Exception as exc:
                errors.append(f"cloud_ev:{ev.id}:{type(exc).__name__}")
        for raw_path in (ev.original_path, ev.working_path):
            if raw_path:
                try:
                    p = Path(raw_path).resolve()
                    if not any(p.is_relative_to(base.resolve() / sanitize_owner_segment(uid)) for base in (settings.originals_dir, settings.working_dir)):
                        raise ValueError("Evidence path ownership mismatch")
                    if p.exists() and p.is_file():
                        p.unlink(missing_ok=True)
                        summary["disk_files_deleted"] += 1
                except Exception as exc:
                    errors.append(f"disk_ev:{ev.id}:{type(exc).__name__}")

    for sess in staging_sessions:
        if sess.storage_ref:
            try:
                from app.services.storage_service import assert_owned_object
                assert_owned_object(sess.storage_ref, uid, sess.investigation_id, "staging_archives")
                delete_staging_object(sess.storage_ref)
                summary["cloud_objects_deleted"] += 1
            except Exception as exc:
                errors.append(f"cloud_stg:{sess.id}:{type(exc).__name__}")
        if sess.local_stage_dir:
            try:
                stage_path = Path(sess.local_stage_dir).resolve()
                if not stage_path.is_relative_to(settings.archive_staging_dir.resolve() / sanitize_owner_segment(uid)):
                    raise ValueError("Staging ownership mismatch")
                if stage_path.exists():
                    shutil.rmtree(stage_path)
            except Exception as exc:
                errors.append(f"staging:{sess.id}:{type(exc).__name__}")

    # Remove per-owner isolated folders & generated PDF files
    owner_seg = sanitize_owner_segment(uid)
    for base in (settings.originals_dir, settings.working_dir, settings.archive_staging_dir):
        try:
            owner_dir = resolve_safe_path(base, owner_seg)
            if owner_dir.exists() and owner_dir.is_dir():
                shutil.rmtree(owner_dir)
        except Exception as exc:
            errors.append(f"owner_directory:{type(exc).__name__}")
    for inv_id in inv_ids:
        for rep_path in settings.reports_dir.glob(f"TraceMind_Report_{inv_id}_*.pdf"):
            try:
                rep_path.unlink(missing_ok=True)
                summary["disk_files_deleted"] += 1
            except OSError as exc:
                errors.append(f"report:{inv_id}:{type(exc).__name__}")

    if errors:
        if gw is not None:
            gw.status = "EXPIRED"
        audit = CleanupAuditLog(
            id=generate_id("CLN"),
            target_uid=uid,
            action=reason,
            dry_run=False,
            status="PARTIAL_FAILURE",
            items_removed_json=summary,
            error_message="; ".join(errors)[:2000],
        )
        db.add(audit)
        db.commit()
        return {
            "uid": uid,
            "status": "PARTIAL_FAILURE",
            "dry_run": False,
            "items_removed": summary,
            "errors": errors,
        }

    # 2. Delete DB entities owned strictly by this guest uid
    db.query(ArchiveStagingSession).filter(ArchiveStagingSession.owner_uid == uid).delete(synchronize_session=False)
    db.query(AnalysisJob).filter(AnalysisJob.owner_uid == uid).delete(synchronize_session=False)
    db.query(ActivityEvent).filter(ActivityEvent.owner_uid == uid).delete(synchronize_session=False)
    db.query(NotificationItem).filter(NotificationItem.owner_uid == uid).delete(synchronize_session=False)

    # Delete investigations through ORM so cascade="all, delete-orphan" cleans child forensic tables
    for inv in investigations:
        db.delete(inv)
    db.flush()

    # Retain consumption through the daily rolling window while removing evidence links.
    db.query(QuotaReservation).filter(QuotaReservation.owner_uid == uid).update(
        {"investigation_id": None, "job_id": None}, synchronize_session=False
    )
    db.query(UserProfile).filter(UserProfile.uid == uid, UserProfile.account_type == "guest").delete(
        synchronize_session=False
    )

    now = _utcnow()
    if gw is not None:
        gw.status = "DELETED"
        gw.deleted_at = now

    if delete_auth_user:
        summary["auth_user_deleted"] = _delete_supabase_anonymous_user(uid)

    audit = CleanupAuditLog(
        id=generate_id("CLN"),
        target_uid=uid,
        action=reason,
        dry_run=False,
        status="COMPLETED",
        items_removed_json=summary,
    )
    db.add(audit)
    db.commit()
    return {"uid": uid, "status": "DELETED", "dry_run": False, "items_removed": summary}


def cleanup_expired_guests(
    db: Session,
    *,
    dry_run: bool = False,
    delete_auth_users: bool = False,
) -> Dict[str, Any]:
    """Find and safely clean up all expired guest workspaces."""
    now = _utcnow()
    if not dry_run:
        from app.services.analysis_job_service import recover_stale_jobs
        recover_stale_jobs(db)
        from app.services.archive_service import cleanup_expired_staging_sessions
        cleanup_expired_staging_sessions(db)
    candidates = (
        db.query(GuestWorkspace)
        .filter(GuestWorkspace.status != "DELETED" if not delete_auth_users else GuestWorkspace.uid.isnot(None))
        .all()
    )
    expired_uids: List[str] = []
    for gw in candidates:
        exp = _as_utc(gw.expires_at)
        if gw.status == "EXPIRED" or (exp is not None and exp <= now):
            if not _is_protected_permanent_account(db, gw.uid):
                expired_uids.append(gw.uid)

    if not dry_run:
        cutoff = now - timedelta(days=1)
        db.query(QuotaReservation).filter(QuotaReservation.created_at < cutoff,
            QuotaReservation.status.in_(["COMPLETED", "FAILED", "CANCELLED", "RELEASED"])).delete(synchronize_session=False)
        db.commit()
    results = []
    deleted_count = 0
    skipped_count = 0
    failed_count = 0
    for uid in expired_uids:
        res = cleanup_guest_workspace(
            db,
            uid,
            dry_run=dry_run,
            delete_auth_user=delete_auth_users,
            reason="EXPIRED_CLEANUP",
        )
        results.append(res)
        if res["status"] in {"DELETED", "DRY_RUN"}:
            deleted_count += 1
        elif res["status"] in {"SKIPPED_ACTIVE_JOB", "SKIPPED_ACTIVE_OPERATION"}:
            skipped_count += 1
        elif res["status"] == "PARTIAL_FAILURE":
            failed_count += 1

    return {
        "checked_workspaces": len(candidates),
        "eligible_expired": len(expired_uids),
        "cleaned_count": deleted_count,
        "skipped_active_count": skipped_count,
        "failed_count": failed_count,
        "dry_run": dry_run,
        "results": results,
    }
