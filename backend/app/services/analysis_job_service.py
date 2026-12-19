"""Bounded ML analysis job queue, concurrency protection, duplicate guard, and stale recovery."""

from datetime import datetime, timedelta, timezone
import logging
import threading
from typing import Any, Dict, List, Optional

from fastapi import HTTPException, status
from sqlalchemy.orm import Session, sessionmaker

from app.auth.supabase_auth import WorkspaceUser
from app.config import settings
from app.models.entities import AnalysisJob, EvidenceFile, Investigation
from app.services.activity_service import record_activity
from app.services.analysis_orchestrator import run_investigation_analysis
from app.services.quota_service import (
    check_guest_feature_enabled,
    enforce_analysis_record_limit,
    finalize_quota_reservation,
    get_effective_limits,
    reserve_analysis_quota,
)
from app.utils.security import generate_id

logger = logging.getLogger(__name__)

_JOB_LOCK = threading.Lock()
_DISPATCH_LOCK = threading.Lock()


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _as_utc(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def recover_stale_jobs(db: Session) -> int:
    """Mark abandoned RUNNING jobs whose heartbeat expired as FAILED so capacity recovers cleanly."""
    cutoff = _utcnow() - timedelta(seconds=settings.analysis_job_stale_seconds)
    stale_jobs = (
        db.query(AnalysisJob)
        .filter(AnalysisJob.status == "RUNNING", AnalysisJob.heartbeat_at < cutoff)
        .all()
    )
    if not stale_jobs:
        return 0
    now = _utcnow()
    for job in stale_jobs:
        job.status = "FAILED"
        job.stage = "STALE_RECOVERED"
        job.completed_at = now
        job.error_message = "Analysis worker did not complete before timeout; slot recovered automatically."
    db.commit()
    return len(stale_jobs)


def _validate_analyzable_investigation(db: Session, investigation_id: str) -> None:
    ev_count = (
        db.query(EvidenceFile)
        .filter(
            EvidenceFile.investigation_id == investigation_id,
            EvidenceFile.is_archive_container.is_(False),
            EvidenceFile.file_format != "ZIP",
        )
        .count()
    )
    if ev_count == 0:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Cannot run analysis: no analyzable evidence files uploaded for this investigation.",
        )


def _compute_queue_position(db: Session, job: AnalysisJob) -> Optional[int]:
    if job.status != "QUEUED":
        return None
    queued = (
        db.query(AnalysisJob)
        .filter(AnalysisJob.status == "QUEUED")
        .order_by(AnalysisJob.created_at.asc())
        .all()
    )
    # Fair priority: approved investigators ahead of queued guests, FIFO within tier
    ordered = sorted(
        queued,
        key=lambda j: (0 if j.account_type == "investigator" else 1, _as_utc(j.created_at) or _utcnow()),
    )
    for idx, item in enumerate(ordered, start=1):
        if item.id == job.id:
            return idx
    return len(ordered) or 1


def serialize_job(db: Session, job: AnalysisJob) -> Dict[str, Any]:
    now = _utcnow()
    created = _as_utc(job.created_at) or now
    started = _as_utc(job.started_at)
    completed = _as_utc(job.completed_at)
    end_ref = completed or now
    elapsed_seconds = round(max(0.0, (end_ref - (started or created)).total_seconds()), 1)
    queue_wait_seconds = round(max(0.0, ((started or now) - created).total_seconds()), 1) if job.status == "QUEUED" else 0.0

    return {
        "job_id": job.id,
        "investigation_id": job.investigation_id,
        "owner_uid": job.owner_uid,
        "account_type": job.account_type,
        "status": job.status,
        "stage": job.stage,
        "queue_position": _compute_queue_position(db, job),
        "elapsed_seconds": elapsed_seconds,
        "queue_wait_seconds": queue_wait_seconds,
        "result": job.result_json,
        "error_message": job.error_message,
        "created_at": job.created_at,
        "started_at": job.started_at,
        "completed_at": job.completed_at,
    }


def _run_job_execution(
    session_factory: sessionmaker,
    job_id: str,
    reservation_id: Optional[str],
    user_email: str,
) -> None:
    db = session_factory()
    try:
        job = db.query(AnalysisJob).filter(AnalysisJob.id == job_id).first()
        if not job or job.status == "CANCELLED":
            if reservation_id:
                finalize_quota_reservation(db, reservation_id, "RELEASED")
            return

        inv = (
            db.query(Investigation)
            .filter(Investigation.id == job.investigation_id, Investigation.owner_uid == job.owner_uid)
            .first()
        )
        if not inv:
            job.status = "FAILED"
            job.stage = "FAILED"
            job.completed_at = _utcnow()
            job.error_message = "Investigation no longer exists."
            db.commit()
            if reservation_id:
                finalize_quota_reservation(db, reservation_id, "RELEASED")
            return

        params = dict(job.params_json or {})
        job.stage = "ANALYZING_PIPELINE"
        job.heartbeat_at = _utcnow()
        db.commit()

        result = run_investigation_analysis(
            db=db,
            investigation=inv,
            w_e=params.get("weight_semantic"),
            w_m=params.get("weight_entity"),
            w_t=params.get("weight_temporal"),
            threshold=params.get("correlation_threshold"),
        )
        # Convert datetime fields for JSON storage
        serializable_result = dict(result)
        if hasattr(serializable_result.get("ran_at"), "isoformat"):
            serializable_result["ran_at"] = serializable_result["ran_at"].isoformat()

        job.status = "COMPLETED"
        job.stage = "COMPLETED"
        job.result_json = serializable_result
        job.completed_at = _utcnow()
        job.heartbeat_at = _utcnow()
        db.commit()

        if reservation_id:
            finalize_quota_reservation(db, reservation_id, "COMPLETED")

        record_activity(
            db,
            owner_uid=job.owner_uid,
            event_type="ANALYSIS_COMPLETED",
            title=f"AI analysis completed on {inv.id} ({result['ecve_findings_created']} ECVE findings)",
            actor_email=user_email,
            investigation_id=inv.id,
            target_id=inv.id,
            notify_level="info",
            notify_message=(
                f"Generated {result['timeline_events_created']} timeline events, "
                f"{result['consistency_findings_created']} consistency flags, and "
                f"{result['ecve_findings_created']} ECVE items requiring verification."
            ),
        )
    except Exception as exc:
        logger.exception("Analysis job %s failed", job_id)
        db.rollback()
        job = db.query(AnalysisJob).filter(AnalysisJob.id == job_id).first()
        if job and job.status != "CANCELLED":
            job.status = "FAILED"
            job.stage = "FAILED"
            job.error_message = str(exc)[:1000]
            job.completed_at = _utcnow()
            job.heartbeat_at = _utcnow()
            db.commit()
        if reservation_id:
            finalize_quota_reservation(db, reservation_id, "FAILED")
    finally:
        db.close()
        _pump_queue(session_factory)


def _pump_queue(session_factory: sessionmaker) -> None:
    """Promote eligible queued jobs up to GLOBAL_MAX_CONCURRENT_ANALYSES with fair priority."""
    with _DISPATCH_LOCK:
        db = session_factory()
        try:
            recover_stale_jobs(db)
            running_count = db.query(AnalysisJob).filter(AnalysisJob.status == "RUNNING").count()
            if running_count >= settings.global_max_concurrent_analyses:
                return
            slots = settings.global_max_concurrent_analyses - running_count
            queued = db.query(AnalysisJob).filter(AnalysisJob.status == "QUEUED").all()
            if not queued:
                return
            ordered = sorted(
                queued,
                key=lambda j: (0 if j.account_type == "investigator" else 1, _as_utc(j.created_at) or _utcnow()),
            )
            to_start = ordered[:slots]
            started_payloads = []
            now = _utcnow()
            for job in to_start:
                job.status = "RUNNING"
                job.stage = "STARTING"
                job.started_at = now
                job.heartbeat_at = now
                params = dict(job.params_json or {})
                started_payloads.append((job.id, params.get("reservation_id"), params.get("actor_email", "")))
            db.commit()
        finally:
            db.close()

        for jid, res_id, actor_email in started_payloads:
            t = threading.Thread(
                target=_run_job_execution,
                args=(session_factory, jid, res_id, actor_email),
                name=f"tm-analysis-{jid}",
                daemon=True,
            )
            t.start()


def submit_analysis_job(
    db: Session,
    user: WorkspaceUser,
    investigation: Investigation,
    *,
    params: Dict[str, Any],
    idempotency_key: Optional[str] = None,
) -> tuple[Dict[str, Any], bool]:
    """Queue or return an existing active ML analysis job. Returns (job_dict, created_new)."""
    check_guest_feature_enabled(user, "ml")
    _validate_analyzable_investigation(db, investigation.id)
    enforce_analysis_record_limit(db, user, investigation.id)

    with _JOB_LOCK:
        recover_stale_jobs(db)

        # Duplicate / idempotency check
        existing_active = (
            db.query(AnalysisJob)
            .filter(
                AnalysisJob.investigation_id == investigation.id,
                AnalysisJob.owner_uid == user.uid,
                AnalysisJob.status.in_(["QUEUED", "RUNNING"]),
            )
            .order_by(AnalysisJob.created_at.desc())
            .first()
        )
        if existing_active:
            return serialize_job(db, existing_active), False

        if idempotency_key:
            recent_cutoff = _utcnow() - timedelta(minutes=5)
            idem_job = (
                db.query(AnalysisJob)
                .filter(
                    AnalysisJob.investigation_id == investigation.id,
                    AnalysisJob.owner_uid == user.uid,
                    AnalysisJob.idempotency_key == idempotency_key,
                    AnalysisJob.created_at >= recent_cutoff,
                    AnalysisJob.status.in_(["QUEUED", "RUNNING", "COMPLETED"]),
                )
                .order_by(AnalysisJob.created_at.desc())
                .first()
            )
            if idem_job:
                return serialize_job(db, idem_job), False

        # Per-user concurrent job limit
        limits = get_effective_limits(user.account_type)
        user_active_count = (
            db.query(AnalysisJob)
            .filter(
                AnalysisJob.owner_uid == user.uid,
                AnalysisJob.status.in_(["QUEUED", "RUNNING"]),
            )
            .count()
        )
        if user_active_count >= int(limits["max_concurrent_analyses"]):
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail={
                    "code": "CONCURRENT_ANALYSIS_LIMIT",
                    "limit": int(limits["max_concurrent_analyses"]),
                    "used": user_active_count,
                    "retry_after_seconds": 15,
                    "message": "You already have an analysis running or queued. Wait for it to finish or cancel it.",
                },
                headers={"Retry-After": "15"},
            )

        # Global bounded queue guard
        global_queued_count = db.query(AnalysisJob).filter(AnalysisJob.status == "QUEUED").count()
        if global_queued_count >= settings.global_max_queued_analyses:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail={
                    "code": "ANALYSIS_QUEUE_FULL",
                    "limit": settings.global_max_queued_analyses,
                    "used": global_queued_count,
                    "retry_after_seconds": 20,
                    "message": "Analysis queue is temporarily full. Please try again in a few moments.",
                },
                headers={"Retry-After": "20"},
            )

        job_id = generate_id("JOB")
        reservation = reserve_analysis_quota(db, user, investigation.id, job_id=job_id)

        job_params = {
            "weight_semantic": params.get("weight_semantic"),
            "weight_entity": params.get("weight_entity"),
            "weight_temporal": params.get("weight_temporal"),
            "correlation_threshold": params.get("correlation_threshold"),
            "reservation_id": reservation.id,
            "actor_email": user.email,
        }
        job = AnalysisJob(
            id=job_id,
            investigation_id=investigation.id,
            owner_uid=user.uid,
            account_type=user.account_type,
            status="QUEUED",
            stage="QUEUED",
            idempotency_key=idempotency_key,
            params_json=job_params,
            created_at=_utcnow(),
            heartbeat_at=_utcnow(),
        )
        db.add(job)
        db.commit()
        db.refresh(job)

        bind = db.get_bind()
        session_factory = sessionmaker(autocommit=False, autoflush=False, bind=bind, future=True)

    _pump_queue(session_factory)

    # Refresh state after immediate promotion check
    db.expire(job)
    db.refresh(job)
    return serialize_job(db, job), True


def cancel_analysis_job(db: Session, user: WorkspaceUser, job_id: str) -> Dict[str, Any]:
    """Cancel a QUEUED analysis job owned by the current user and release its quota reservation."""
    with _JOB_LOCK:
        job = (
            db.query(AnalysisJob)
            .filter(AnalysisJob.id == job_id, AnalysisJob.owner_uid == user.uid)
            .first()
        )
        if not job:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Analysis job not found.")
        if job.status != "QUEUED":
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Cannot cancel job in state '{job.status}'. Only queued jobs can be cancelled.",
            )
        job.status = "CANCELLED"
        job.stage = "CANCELLED"
        job.completed_at = _utcnow()
        res_id = (job.params_json or {}).get("reservation_id")
        db.commit()
        if res_id:
            finalize_quota_reservation(db, res_id, "RELEASED")
        db.refresh(job)
        return serialize_job(db, job)


def execute_analysis_sync(
    db: Session,
    user: WorkspaceUser,
    investigation: Investigation,
    *,
    w_e: Optional[float] = None,
    w_m: Optional[float] = None,
    w_t: Optional[float] = None,
    threshold: Optional[float] = None,
) -> Dict[str, Any]:
    """Execute synchronous ML analysis with duplicate guard, concurrency limit, and atomic quota."""
    check_guest_feature_enabled(user, "ml")
    _validate_analyzable_investigation(db, investigation.id)
    enforce_analysis_record_limit(db, user, investigation.id)

    with _JOB_LOCK:
        recover_stale_jobs(db)
        existing_active = (
            db.query(AnalysisJob)
            .filter(
                AnalysisJob.investigation_id == investigation.id,
                AnalysisJob.owner_uid == user.uid,
                AnalysisJob.status.in_(["QUEUED", "RUNNING"]),
            )
            .first()
        )
        if existing_active:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={
                    "code": "ANALYSIS_ALREADY_IN_PROGRESS",
                    "job_id": existing_active.id,
                    "message": "An analysis is already queued or running for this investigation.",
                },
            )

        running_global = db.query(AnalysisJob).filter(AnalysisJob.status == "RUNNING").count()
        if running_global >= settings.global_max_concurrent_analyses:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail={
                    "code": "ANALYSIS_CAPACITY_BUSY",
                    "retry_after_seconds": 15,
                    "message": "Another ML analysis is currently running. Submit as a queued job or retry shortly.",
                },
                headers={"Retry-After": "15"},
            )

        job_id = generate_id("JOB")
        reservation = reserve_analysis_quota(db, user, investigation.id, job_id=job_id)
        now = _utcnow()
        job = AnalysisJob(
            id=job_id,
            investigation_id=investigation.id,
            owner_uid=user.uid,
            account_type=user.account_type,
            status="RUNNING",
            stage="ANALYZING_PIPELINE",
            params_json={
                "weight_semantic": w_e,
                "weight_entity": w_m,
                "weight_temporal": w_t,
                "correlation_threshold": threshold,
                "reservation_id": reservation.id,
            },
            created_at=now,
            started_at=now,
            heartbeat_at=now,
        )
        db.add(job)
        db.commit()

    try:
        result = run_investigation_analysis(
            db=db,
            investigation=investigation,
            w_e=w_e,
            w_m=w_m,
            w_t=w_t,
            threshold=threshold,
        )
        serializable_result = dict(result)
        if hasattr(serializable_result.get("ran_at"), "isoformat"):
            serializable_result["ran_at"] = serializable_result["ran_at"].isoformat()

        job.status = "COMPLETED"
        job.stage = "COMPLETED"
        job.result_json = serializable_result
        job.completed_at = _utcnow()
        job.heartbeat_at = _utcnow()
        db.commit()
        finalize_quota_reservation(db, reservation.id, "COMPLETED")
        return result
    except Exception as exc:
        db.rollback()
        job = db.query(AnalysisJob).filter(AnalysisJob.id == job_id).first()
        if job:
            job.status = "FAILED"
            job.stage = "FAILED"
            job.error_message = str(exc)[:1000]
            job.completed_at = _utcnow()
            job.heartbeat_at = _utcnow()
            db.commit()
        finalize_quota_reservation(db, reservation.id, "FAILED")
        raise
