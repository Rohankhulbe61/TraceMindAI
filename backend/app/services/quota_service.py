"""Backend-enforced resource quotas, atomic reservations, and usage reporting."""

from datetime import datetime, timedelta, timezone
import hashlib
import math
import threading
from typing import Any, Dict, Literal, Optional

from fastapi import HTTPException, status
from sqlalchemy import func, text
from sqlalchemy.orm import Session

from app.auth.supabase_auth import WorkspaceUser
from app.config import settings
from app.models.entities import (
    EvidenceFile,
    EvidenceRecord,
    Investigation,
    QuotaReservation,
)
from app.services.evidence_classification import classify_evidence_role
from app.utils.security import generate_id

_QUOTA_LOCK = threading.Lock()
_ACTIVE_RESERVATION_STATUSES = ("RESERVED", "COMPLETED")


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _as_utc(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _acquire_db_quota_guard(db: Session, lock_key: str) -> None:
    """Acquire a transaction-scoped PostgreSQL advisory lock when running on PostgreSQL."""
    if not settings.is_postgres:
        return
    try:
        bind = db.get_bind()
        if bind is not None and bind.dialect.name == "postgresql":
            digest = hashlib.sha256(lock_key.encode("utf-8")).digest()
            key_int = int.from_bytes(digest[:8], "big", signed=True)
            db.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": key_int})
    except Exception:
        # Fallback gracefully if connection/dialect does not support advisory locks
        pass


def get_effective_limits(account_type: str) -> Dict[str, Any]:
    """Return authoritative server-side resource limits for guest or investigator."""
    if account_type == "guest":
        return {
            "max_investigations": settings.guest_max_investigations,
            "max_files_per_investigation": settings.guest_max_files_per_investigation,
            "max_file_size_mb": settings.guest_max_file_size_mb,
            "max_file_size_bytes": settings.guest_max_file_size_mb * 1024 * 1024,
            "max_total_storage_mb": settings.guest_max_total_storage_mb,
            "max_total_storage_bytes": settings.guest_max_total_storage_mb * 1024 * 1024,
            "max_analyses_per_hour": settings.guest_max_analyses_per_hour,
            "max_analyses_per_day": settings.guest_max_analyses_per_day,
            "max_concurrent_analyses": settings.guest_max_concurrent_analyses,
            "max_reports_per_hour": settings.guest_max_reports_per_hour,
            "max_api_requests_per_minute": settings.guest_max_api_requests_per_minute,
            "max_records_per_analysis": settings.guest_max_records_per_analysis,
            "max_archive_extracted_size_mb": settings.guest_max_archive_extracted_size_mb,
            "max_archive_extracted_size_bytes": settings.guest_max_archive_extracted_size_mb * 1024 * 1024,
            "max_archive_files": settings.guest_max_archive_files,
            "max_archive_compressed_bytes": min(
                settings.max_archive_compressed_bytes,
                settings.guest_max_archive_extracted_size_mb * 1024 * 1024,
            ),
            "workspace_expiry_hours": settings.guest_workspace_expiry_hours,
        }

    return {
        "max_investigations": None,
        "max_files_per_investigation": settings.investigator_max_files_per_investigation,
        "max_file_size_mb": settings.investigator_max_file_size_mb,
        "max_file_size_bytes": settings.investigator_max_file_size_mb * 1024 * 1024,
        "max_total_storage_mb": None,
        "max_total_storage_bytes": None,
        "max_analyses_per_hour": settings.investigator_max_analyses_per_hour,
        "max_analyses_per_day": settings.investigator_max_analyses_per_day,
        "max_concurrent_analyses": settings.investigator_max_concurrent_analyses,
        "max_reports_per_hour": settings.investigator_max_reports_per_hour,
        "max_api_requests_per_minute": settings.investigator_max_api_requests_per_minute,
        "max_records_per_analysis": None,
        "max_archive_extracted_size_mb": settings.max_archive_uncompressed_mb,
        "max_archive_extracted_size_bytes": settings.max_archive_uncompressed_bytes,
        "max_archive_files": settings.max_archive_file_count,
        "max_archive_compressed_bytes": settings.max_archive_compressed_bytes,
        "workspace_expiry_hours": None,
    }


def check_guest_feature_enabled(
    user: WorkspaceUser,
    feature: Literal["ml", "uploads", "reports"],
) -> None:
    """Enforce server-side emergency controls for Guest Mode capabilities."""
    if user.account_type != "guest":
        return
    if not settings.guest_mode_enabled:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={
                "code": "GUEST_MODE_DISABLED",
                "message": "Guest access is temporarily disabled by the administrator.",
            },
        )
    if feature == "ml" and not settings.guest_ml_enabled:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={
                "code": "GUEST_ML_DISABLED",
                "message": (
                    "Guest ML analysis is temporarily paused for capacity protection. "
                    "You can still inspect your existing findings, timelines, and graphs."
                ),
            },
        )
    if feature == "uploads" and not settings.guest_uploads_enabled:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={
                "code": "GUEST_UPLOADS_DISABLED",
                "message": "Guest evidence uploads are temporarily paused by the administrator.",
            },
        )
    if feature == "reports" and not settings.guest_reports_enabled:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={
                "code": "GUEST_REPORTS_DISABLED",
                "message": "Guest PDF report generation is temporarily paused by the administrator.",
            },
        )


def _window_reset_info(
    db: Session,
    *,
    owner_uid: Optional[str],
    account_type: Optional[str],
    resource_type: str,
    window: timedelta,
    now: datetime,
) -> tuple[int, Optional[datetime]]:
    cutoff = now - window
    q = db.query(QuotaReservation.created_at).filter(
        QuotaReservation.resource_type == resource_type,
        QuotaReservation.status.in_(_ACTIVE_RESERVATION_STATUSES),
        QuotaReservation.created_at >= cutoff,
    )
    if owner_uid is not None:
        q = q.filter(QuotaReservation.owner_uid == owner_uid)
    if account_type is not None:
        q = q.filter(QuotaReservation.account_type == account_type)
    timestamps = [row[0] for row in q.order_by(QuotaReservation.created_at.asc()).all()]
    if not timestamps:
        return 0, None
    oldest = _as_utc(timestamps[0])
    reset_at = (oldest + window) if oldest else None
    return len(timestamps), reset_at


def _raise_quota_exceeded(
    *,
    quota_type: str,
    limit: int,
    used: int,
    reset_at: Optional[datetime],
    message: str,
) -> None:
    now = _utcnow()
    retry_after = 60
    if reset_at is not None:
        retry_after = max(1, int(math.ceil((_as_utc(reset_at) - now).total_seconds())))
    raise HTTPException(
        status_code=status.HTTP_429_TOO_MANY_REQUESTS,
        detail={
            "code": "QUOTA_EXCEEDED",
            "quota_type": quota_type,
            "limit": limit,
            "used": used,
            "retry_after_seconds": retry_after,
            "reset_at": reset_at.isoformat() if reset_at else None,
            "message": message,
        },
        headers={"Retry-After": str(retry_after)},
    )


def enforce_investigation_creation_quota(db: Session, user: WorkspaceUser) -> None:
    """Enforce maximum investigation count per guest workspace."""
    limits = get_effective_limits(user.account_type)
    max_inv = limits["max_investigations"]
    if max_inv is None:
        return
    with _QUOTA_LOCK:
        _acquire_db_quota_guard(db, f"inv:{user.uid}")
        used = (
            db.query(func.count(Investigation.id))
            .filter(Investigation.owner_uid == user.uid)
            .scalar()
            or 0
        )
        if used >= max_inv:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail={
                    "code": "QUOTA_EXCEEDED",
                    "quota_type": "investigations",
                    "limit": max_inv,
                    "used": used,
                    "retry_after_seconds": 0,
                    "reset_at": None,
                    "message": (
                        f"Guest workspace limit reached ({used}/{max_inv} investigations). "
                        "Delete an existing guest investigation to create a new one."
                    ),
                },
            )


def enforce_upload_quota(
    db: Session,
    user: WorkspaceUser,
    investigation_id: str,
    new_files_count: int,
    new_bytes: int,
) -> None:
    """Enforce emergency upload flags, per-investigation file counts, and total storage limits."""
    check_guest_feature_enabled(user, "uploads")
    limits = get_effective_limits(user.account_type)

    with _QUOTA_LOCK:
        _acquire_db_quota_guard(db, f"upload:{user.uid}")
        existing_files = (
            db.query(func.count(EvidenceFile.id))
            .filter(EvidenceFile.investigation_id == investigation_id, EvidenceFile.owner_uid == user.uid)
            .scalar()
            or 0
        )
        max_files = limits["max_files_per_investigation"]
        if max_files is not None and (existing_files + new_files_count) > max_files:
            raise HTTPException(
                status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                detail={
                    "code": "QUOTA_EXCEEDED",
                    "quota_type": "files_per_investigation",
                    "limit": max_files,
                    "used": existing_files,
                    "message": (
                        f"Investigation file limit exceeded ({existing_files} existing + {new_files_count} new > "
                        f"{max_files} files per investigation)."
                    ),
                },
            )

        max_storage_bytes = limits["max_total_storage_bytes"]
        if max_storage_bytes is not None:
            used_bytes = (
                db.query(func.coalesce(func.sum(EvidenceFile.file_size), 0))
                .filter(EvidenceFile.owner_uid == user.uid)
                .scalar()
                or 0
            )
            if (int(used_bytes) + int(new_bytes)) > max_storage_bytes:
                used_mb = round(int(used_bytes) / (1024 * 1024), 2)
                limit_mb = limits["max_total_storage_mb"]
                raise HTTPException(
                    status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                    detail={
                        "code": "QUOTA_EXCEEDED",
                        "quota_type": "total_storage_bytes",
                        "limit": max_storage_bytes,
                        "used": int(used_bytes),
                        "message": (
                            f"Guest storage quota exceeded ({used_mb} MB used of {limit_mb} MB). "
                            "Delete unused evidence files or investigations to free space."
                        ),
                    },
                )


def enforce_analysis_record_limit(db: Session, user: WorkspaceUser, investigation_id: str) -> None:
    """Enforce maximum extracted record count before running expensive ML inference."""
    limits = get_effective_limits(user.account_type)
    max_records = limits["max_records_per_analysis"]
    if max_records is None:
        return
    ev_files = db.query(EvidenceFile).filter(EvidenceFile.investigation_id == investigation_id).all()
    incident_ids = [ev.id for ev in ev_files if classify_evidence_role(ev) == "INCIDENT_EVIDENCE"]
    if not incident_ids:
        return
    rec_count = (
        db.query(func.count(EvidenceRecord.id))
        .filter(
            EvidenceRecord.investigation_id == investigation_id,
            EvidenceRecord.evidence_id.in_(incident_ids),
        )
        .scalar()
        or 0
    )
    if rec_count > max_records:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail={
                "code": "QUOTA_EXCEEDED",
                "quota_type": "records_per_analysis",
                "limit": max_records,
                "used": rec_count,
                "message": (
                    f"Investigation contains {rec_count} records, exceeding the guest analysis limit of "
                    f"{max_records} records per run."
                ),
            },
        )


def reserve_analysis_quota(
    db: Session,
    user: WorkspaceUser,
    investigation_id: str,
    *,
    job_id: Optional[str] = None,
) -> QuotaReservation:
    """Atomically verify and reserve one ML analysis slot against per-user and global quotas."""
    check_guest_feature_enabled(user, "ml")
    limits = get_effective_limits(user.account_type)
    now = _utcnow()

    with _QUOTA_LOCK:
        _acquire_db_quota_guard(db, "quota:analysis:global")

        # 1. Per-user hourly limit
        used_hr, reset_hr = _window_reset_info(
            db,
            owner_uid=user.uid,
            account_type=None,
            resource_type="ANALYSIS",
            window=timedelta(hours=1),
            now=now,
        )
        limit_hr = int(limits["max_analyses_per_hour"])
        if used_hr >= limit_hr:
            mins = max(1, int(math.ceil(((_as_utc(reset_hr) - now).total_seconds()) / 60))) if reset_hr else 60
            _raise_quota_exceeded(
                quota_type="analyses_per_hour",
                limit=limit_hr,
                used=used_hr,
                reset_at=reset_hr,
                message=(
                    f"{'Guest' if user.account_type == 'guest' else 'Investigator'} analysis limit reached. "
                    f"You have used all {limit_hr} analyses available during this hour. "
                    f"You can continue exploring your existing investigation results. "
                    f"New analyses will become available in {mins} minute(s)."
                ),
            )

        # 2. Per-user daily limit
        used_day, reset_day = _window_reset_info(
            db,
            owner_uid=user.uid,
            account_type=None,
            resource_type="ANALYSIS",
            window=timedelta(days=1),
            now=now,
        )
        limit_day = int(limits["max_analyses_per_day"])
        if used_day >= limit_day:
            hrs = max(1, int(math.ceil(((_as_utc(reset_day) - now).total_seconds()) / 3600))) if reset_day else 24
            _raise_quota_exceeded(
                quota_type="analyses_per_day",
                limit=limit_day,
                used=used_day,
                reset_at=reset_day,
                message=(
                    f"Daily analysis limit reached ({used_day}/{limit_day}). "
                    f"You can continue exploring existing results. "
                    f"New analyses will become available in approximately {hrs} hour(s)."
                ),
            )

        # 3. Global guest protection pool (preserves capacity for permanent investigators)
        if user.account_type == "guest":
            g_hr_used, g_hr_reset = _window_reset_info(
                db,
                owner_uid=None,
                account_type="guest",
                resource_type="ANALYSIS",
                window=timedelta(hours=1),
                now=now,
            )
            if g_hr_used >= settings.global_guest_analyses_per_hour:
                _raise_quota_exceeded(
                    quota_type="global_guest_analyses_per_hour",
                    limit=settings.global_guest_analyses_per_hour,
                    used=g_hr_used,
                    reset_at=g_hr_reset,
                    message=(
                        "Global guest analysis capacity for this hour is currently full. "
                        "Existing investigation results remain available to explore."
                    ),
                )

            g_day_used, g_day_reset = _window_reset_info(
                db,
                owner_uid=None,
                account_type="guest",
                resource_type="ANALYSIS",
                window=timedelta(days=1),
                now=now,
            )
            if g_day_used >= settings.global_guest_analyses_per_day:
                _raise_quota_exceeded(
                    quota_type="global_guest_analyses_per_day",
                    limit=settings.global_guest_analyses_per_day,
                    used=g_day_used,
                    reset_at=g_day_reset,
                    message=(
                        "Daily global guest ML capacity has been reached. "
                        "Approved investigators retain reserved capacity."
                    ),
                )

        res = QuotaReservation(
            id=generate_id("QTA"),
            owner_uid=user.uid,
            account_type=user.account_type,
            resource_type="ANALYSIS",
            status="RESERVED",
            investigation_id=investigation_id,
            job_id=job_id,
            units=1,
            created_at=now,
            updated_at=now,
        )
        db.add(res)
        db.commit()
        db.refresh(res)
        return res


def finalize_quota_reservation(db: Session, reservation_id: str, new_status: str) -> None:
    """Update a QuotaReservation status (e.g., COMPLETED, RELEASED, FAILED) cleanly."""
    with _QUOTA_LOCK:
        res = db.query(QuotaReservation).filter(QuotaReservation.id == reservation_id).first()
        if res is not None:
            res.status = new_status
            res.updated_at = _utcnow()
            db.commit()


def reserve_report_quota(db: Session, user: WorkspaceUser, investigation_id: str) -> QuotaReservation:
    """Atomically verify and reserve one PDF report generation slot."""
    check_guest_feature_enabled(user, "reports")
    limits = get_effective_limits(user.account_type)
    limit_hr = int(limits["max_reports_per_hour"])
    now = _utcnow()

    with _QUOTA_LOCK:
        _acquire_db_quota_guard(db, f"quota:report:{user.uid}")
        used_hr, reset_hr = _window_reset_info(
            db,
            owner_uid=user.uid,
            account_type=None,
            resource_type="REPORT",
            window=timedelta(hours=1),
            now=now,
        )
        if used_hr >= limit_hr:
            mins = max(1, int(math.ceil(((_as_utc(reset_hr) - now).total_seconds()) / 60))) if reset_hr else 60
            _raise_quota_exceeded(
                quota_type="reports_per_hour",
                limit=limit_hr,
                used=used_hr,
                reset_at=reset_hr,
                message=(
                    f"Hourly report generation limit reached ({used_hr}/{limit_hr}). "
                    f"New PDF exports will be available in {mins} minute(s)."
                ),
            )

        res = QuotaReservation(
            id=generate_id("QTR"),
            owner_uid=user.uid,
            account_type=user.account_type,
            resource_type="REPORT",
            status="COMPLETED",
            investigation_id=investigation_id,
            units=1,
            created_at=now,
            updated_at=now,
        )
        db.add(res)
        db.commit()
        db.refresh(res)
        return res


def get_usage_summary(db: Session, user: WorkspaceUser) -> Dict[str, Any]:
    """Compute real-time backend quota consumption and remaining workspace lifetime."""
    limits = get_effective_limits(user.account_type)
    now = _utcnow()

    inv_used = (
        db.query(func.count(Investigation.id))
        .filter(Investigation.owner_uid == user.uid)
        .scalar()
        or 0
    )
    storage_used_bytes = int(
        db.query(func.coalesce(func.sum(EvidenceFile.file_size), 0))
        .filter(EvidenceFile.owner_uid == user.uid)
        .scalar()
        or 0
    )
    analyses_hr_used, analyses_hr_reset = _window_reset_info(
        db, owner_uid=user.uid, account_type=None, resource_type="ANALYSIS", window=timedelta(hours=1), now=now
    )
    analyses_day_used, analyses_day_reset = _window_reset_info(
        db, owner_uid=user.uid, account_type=None, resource_type="ANALYSIS", window=timedelta(days=1), now=now
    )
    reports_hr_used, reports_hr_reset = _window_reset_info(
        db, owner_uid=user.uid, account_type=None, resource_type="REPORT", window=timedelta(hours=1), now=now
    )

    expires_at = _as_utc(user.workspace_expires_at)
    remaining_seconds = max(0, int((expires_at - now).total_seconds())) if expires_at else None

    return {
        "uid": user.uid,
        "account_type": user.account_type,
        "is_anonymous": user.is_anonymous,
        "investigations_used": int(inv_used),
        "investigations_limit": limits["max_investigations"],
        "files_per_investigation_limit": limits["max_files_per_investigation"],
        "max_file_size_mb": limits["max_file_size_mb"],
        "storage_used_bytes": storage_used_bytes,
        "storage_limit_bytes": limits["max_total_storage_bytes"],
        "storage_limit_mb": limits["max_total_storage_mb"],
        "analyses_hour_used": analyses_hr_used,
        "analyses_hour_limit": limits["max_analyses_per_hour"],
        "analyses_day_used": analyses_day_used,
        "analyses_day_limit": limits["max_analyses_per_day"],
        "reports_hour_used": reports_hr_used,
        "reports_hour_limit": limits["max_reports_per_hour"],
        "max_records_per_analysis": limits["max_records_per_analysis"],
        "max_archive_extracted_size_mb": limits["max_archive_extracted_size_mb"],
        "max_archive_files": limits["max_archive_files"],
        "workspace_expires_at": expires_at,
        "remaining_seconds": remaining_seconds,
        "next_analysis_reset_at": analyses_hr_reset if analyses_hr_used >= limits["max_analyses_per_hour"] else analyses_day_reset,
        "next_report_reset_at": reports_hr_reset,
        "privacy_acknowledged": user.privacy_acknowledged,
        "guest_controls": {
            "guest_mode_enabled": settings.guest_mode_enabled,
            "guest_ml_enabled": settings.guest_ml_enabled,
            "guest_uploads_enabled": settings.guest_uploads_enabled,
            "guest_reports_enabled": settings.guest_reports_enabled,
        },
    }
