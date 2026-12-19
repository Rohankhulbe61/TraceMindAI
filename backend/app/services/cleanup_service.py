"""Safe, idempotent cleanup service for expired or user-deleted guest workspaces."""

from datetime import datetime, timezone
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
    UserProfile,
    WorkspaceMember,
)
from app.services.evidence_classification import classify_evidence_role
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
    return False


def _delete_supabase_anonymous_user(uid: str) -> bool:
    """Safely delete an expired anonymous user from Supabase Auth if service role key is set."""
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
            if not user_data.get("is_anonymous", False):
                logger.warning("Refusing to delete non-anonymous Supabase user %s during guest cleanup.", uid)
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
    if _is_protected_permanent_account(db, uid):
        raise ValueError(f"Refusing cleanup: '{uid}' is a protected or permanent workspace.")

    gw = db.query(GuestWorkspace).filter(GuestWorkspace.uid == uid).first()
    if gw is not None and gw.status == "DELETED":
        return {
            "uid": uid,
            "status": "ALREADY_DELETED",
            "dry_run": dry_run,
            "items_removed": {},
        }

    # Never delete while an ML analysis job is actively RUNNING for this workspace
    running_jobs = (
        db.query(AnalysisJob)
        .filter(AnalysisJob.owner_uid == uid, AnalysisJob.status == "RUNNING")
        .count()
    )
    if running_jobs > 0:
        return {
            "uid": uid,
            "status": "SKIPPED_ACTIVE_JOB",
            "dry_run": dry_run,
            "items_removed": {"running_jobs": running_jobs},
        }

    investigations = db.query(Investigation).filter(Investigation.owner_uid == uid).all()
    inv_ids = [inv.id for inv in investigations]
    ev_files = db.query(EvidenceFile).filter(EvidenceFile.owner_uid == uid).all()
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

    errors: List[str] = []
    # 1. Remove durable cloud objects & staging objects first
    for ev in ev_files:
        if ev.cloud_storage_path:
            try:
                delete_object_pair(ev.cloud_storage_path)
                summary["cloud_objects_deleted"] += 1
            except Exception as exc:
                errors.append(f"cloud_ev:{ev.id}:{exc}")
        for raw_path in (ev.original_path, ev.working_path):
            if raw_path:
                try:
                    p = Path(raw_path)
                    if p.exists() and p.is_file():
                        p.unlink(missing_ok=True)
                        summary["disk_files_deleted"] += 1
                except Exception as exc:
                    errors.append(f"disk_ev:{ev.id}:{exc}")

    for sess in staging_sessions:
        if sess.storage_ref:
            try:
                delete_staging_object(sess.storage_ref)
                summary["cloud_objects_deleted"] += 1
            except Exception as exc:
                errors.append(f"cloud_stg:{sess.id}:{exc}")
        if sess.local_stage_dir:
            try:
                shutil.rmtree(Path(sess.local_stage_dir), ignore_errors=True)
            except Exception:
                pass

    # Remove per-owner isolated folders & generated PDF files
    owner_seg = sanitize_owner_segment(uid)
    for base in (settings.originals_dir, settings.working_dir, settings.archive_staging_dir):
        try:
            owner_dir = resolve_safe_path(base, owner_seg)
            if owner_dir.exists() and owner_dir.is_dir():
                shutil.rmtree(owner_dir, ignore_errors=True)
        except Exception:
            pass
    for inv_id in inv_ids:
        try:
            rep_path = resolve_safe_path(settings.reports_dir, f"TraceMind_Report_{inv_id}.pdf")
            if rep_path.exists():
                rep_path.unlink(missing_ok=True)
                summary["disk_files_deleted"] += 1
        except Exception:
            pass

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

    # Keep QuotaReservation history? Remove per-guest reservations only after expiration or keep anonymized?
    # Deleting per-user reservations for expired/deleted guest keeps DB lean without leaking active limits.
    db.query(QuotaReservation).filter(QuotaReservation.owner_uid == uid).delete(synchronize_session=False)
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
    candidates = (
        db.query(GuestWorkspace)
        .filter(GuestWorkspace.status != "DELETED")
        .all()
    )
    expired_uids: List[str] = []
    for gw in candidates:
        exp = _as_utc(gw.expires_at)
        if gw.status == "EXPIRED" or (exp is not None and exp <= now):
            if not _is_protected_permanent_account(db, gw.uid):
                expired_uids.append(gw.uid)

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
        elif res["status"] == "SKIPPED_ACTIVE_JOB":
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
