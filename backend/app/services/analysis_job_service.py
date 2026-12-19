"""Bounded ML analysis job queue, concurrency protection, duplicate guard, and stale recovery."""

from datetime import datetime, timedelta, timezone
from contextlib import contextmanager
import logging
import threading
import time
from typing import Any, Dict, Optional

from fastapi import HTTPException, status
from sqlalchemy.orm import Session, sessionmaker

from app.auth.supabase_auth import WorkspaceUser
from app.config import settings
from app.models.entities import AnalysisJob, EvidenceFile, Investigation, QuotaReservation
from app.services.activity_service import record_activity
from app.services.analysis_orchestrator import run_investigation_analysis
from app.services.interactive_guard import invalidate_investigation_cache
from app.services.local_file_cleanup_service import sweep_replica_local_files_safe
from app.services.quota_service import (
    check_guest_feature_enabled,
    enforce_analysis_record_limit,
    acquire_guard,
    check_workspace,
    get_effective_limits,
    reserve_analysis_quota,
)
from app.utils.security import generate_id

logger = logging.getLogger(__name__)


class LeaseLostError(RuntimeError):
    """Raised when an analysis worker loses its database lease mid-pipeline."""




def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _as_utc(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def recover_stale_jobs(db: Session) -> int:
    acquire_guard(db, "analysis")
    cutoff = _utcnow() - timedelta(seconds=settings.analysis_job_stale_seconds)
    query = db.query(AnalysisJob).filter(
        AnalysisJob.status == "RUNNING", AnalysisJob.heartbeat_at < cutoff
    )
    if db.get_bind().dialect.name == "postgresql":
        query = query.with_for_update(skip_locked=True)
    stale = query.populate_existing().all()
    for job in stale:
        job.status = "FAILED"
        job.stage = "STALE_RECOVERED"
        job.error_message = "Worker stopped renewing its lease."
        job.completed_at = _utcnow()
        _set_usage(db, job, "FAILED")
    if stale:
        db.commit()
    return len(stale)


def _set_usage(db, job, status):
    db.query(QuotaReservation).filter_by(job_id=job.id).update(
        {"status": status, "updated_at": _utcnow()}, synchronize_session=False
    )


def _priority(job):
    # Five minutes of investigator priority, then FIFO regardless of account type.
    created = _as_utc(job.created_at)
    return (created + timedelta(minutes=5 if job.account_type == "guest" else 0), created, job.id)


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
        key=_priority,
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


def _owned_run(db, job_id):
    return db.query(AnalysisJob).filter(
        AnalysisJob.id == job_id, AnalysisJob.status == "RUNNING",
        AnalysisJob.heartbeat_at >= _utcnow() - timedelta(seconds=settings.analysis_job_stale_seconds)
    )


@contextmanager
def _heartbeat(factory, job_id):
    stopped = threading.Event()

    def renew():
        while not stopped.wait(min(15, settings.analysis_job_stale_seconds / 3)):
            try:
                with factory.begin() as db:
                    if not _owned_run(db, job_id).update({"heartbeat_at": _utcnow()}, synchronize_session=False):
                        return
            except Exception:
                logger.warning("Heartbeat unavailable for job %s", job_id)

    thread = threading.Thread(target=renew, name="analysis-heartbeat", daemon=True)
    thread.start()
    try:
        yield
    finally:
        stopped.set()
        thread.join(timeout=1)


def _execute(factory, job_id):
    def _update_stage(stage_name: str) -> None:
        with factory.begin() as stage_db:
            updated = _owned_run(stage_db, job_id).update(
                {"stage": stage_name, "heartbeat_at": _utcnow()},
                synchronize_session=False,
            )
            if not updated:
                raise LeaseLostError("Analysis worker lost its lease.")

    with factory() as db:
        owns_run = False
        try:
            # STARTING can be consumed once. Recovery terminates a job permanently.
            if not _owned_run(db, job_id).filter_by(stage="STARTING").update(
                {"stage": "ANALYZING_PIPELINE"}, synchronize_session=False
            ):
                raise LeaseLostError("Analysis lease is unavailable.")
            job = db.get(AnalysisJob, job_id)
            params = dict(job.params_json or {})
            inv_id, uid, acct_type = job.investigation_id, job.owner_uid, job.account_type
            check_workspace(db, WorkspaceUser(uid=uid, account_type=acct_type))
            db.commit()
            owns_run = True
            with _heartbeat(factory, job_id):
                inv = db.query(Investigation).filter_by(id=inv_id, owner_uid=uid).one()
                result = run_investigation_analysis(
                    db=db,
                    investigation=inv,
                    w_e=params.get("weight_semantic"),
                    w_m=params.get("weight_entity"),
                    w_t=params.get("weight_temporal"),
                    threshold=params.get("correlation_threshold"),
                    auto_commit=False,
                    detached_inference=True,
                    progress_callback=_update_stage,
                )
                payload = dict(result)
                payload["ran_at"] = payload["ran_at"].isoformat()
                invalidate_investigation_cache(db, inv_id)
                # The conditional update fences every derived write in this transaction.
                if not _owned_run(db, job_id).update({
                    "status": "COMPLETED", "stage": "COMPLETED", "result_json": payload,
                    "completed_at": _utcnow()
                }, synchronize_session=False):
                    raise LeaseLostError("Analysis worker lost its lease.")
                _set_usage(db, job, "COMPLETED")
                db.commit()
            return result
        except LeaseLostError:
            db.rollback()
            raise
        except Exception:
            db.rollback()
            if owns_run and _owned_run(db, job_id).update({
                "status": "FAILED", "stage": "FAILED", "error_message": "Analysis failed.",
                "completed_at": _utcnow()
            }, synchronize_session=False):
                _set_usage(db, db.get(AnalysisJob, job_id), "FAILED")
                db.commit()
            raise


def _run_job_execution(factory, job_id):
    try:
        result = _execute(factory, job_id)
        with factory() as db:
            job = db.get(AnalysisJob, job_id)
            if job:
                record_activity(db, owner_uid=job.owner_uid, event_type="ANALYSIS_COMPLETED",
                    title=f"AI analysis completed on {job.investigation_id}",
                    actor_email=(job.params_json or {}).get("actor_email", ""),
                    investigation_id=job.investigation_id, target_id=job.investigation_id,
                    notify_level="info", notify_message=f"Generated {result['timeline_events_created']} timeline events.")
    except Exception:
        logger.exception("Analysis worker failed for %s", job_id)
    finally:
        _pump_queue(factory)


def _claim_jobs(db):
    acquire_guard(db, "analysis")
    running = db.query(AnalysisJob).filter_by(status="RUNNING").count()
    slots = max(0, settings.global_max_concurrent_analyses - running)
    claimed = []
    for job in sorted(db.query(AnalysisJob).filter_by(status="QUEUED").all(), key=_priority):
        user = WorkspaceUser(uid=job.owner_uid, account_type=job.account_type)
        try:
            check_workspace(db, user)
            check_guest_feature_enabled(user, "ml")
            enforce_analysis_record_limit(db, user, job.investigation_id)
        except HTTPException:
            job.status = job.stage = "CANCELLED"
            job.completed_at = _utcnow()
            _set_usage(db, job, "RELEASED")
            continue
        if len(claimed) < slots:
            job.status = "RUNNING"
            job.stage = "STARTING"
            job.started_at = job.heartbeat_at = _utcnow()
            _set_usage(db, job, "RUNNING")
            claimed.append(job.id)
    db.commit()
    return claimed


def _pump_queue(factory):
    with factory() as db:
        recover_stale_jobs(db)
        claimed = _claim_jobs(db)
    for job_id in claimed:
        threading.Thread(target=_run_job_execution, args=(factory, job_id),
                         name=f"analysis-{job_id}", daemon=True).start()


def poll_queue(factory, stopped):
    last_local_sweep = 0.0
    while not stopped.is_set():
        try:
            _pump_queue(factory)
        except Exception:
            logger.exception("Queue poll failed")
        now_mono = time.monotonic()
        if (now_mono - last_local_sweep) >= 600.0:
            last_local_sweep = now_mono
            sweep_replica_local_files_safe(factory)
        stopped.wait(5)


@contextmanager
def _admission(db, user):
    if not settings.analysis_accepting_jobs:
        raise HTTPException(503, "Analysis submissions are temporarily paused.")
    recover_stale_jobs(db)
    acquire_guard(db, "analysis")
    check_workspace(db, user)
    try:
        yield
    except Exception:
        db.rollback()
        raise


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

    with _admission(db, user):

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
            idem_job = (
                db.query(AnalysisJob)
                .filter(
                    AnalysisJob.investigation_id == investigation.id,
                    AnalysisJob.owner_uid == user.uid,
                    AnalysisJob.idempotency_key == idempotency_key,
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
        session_factory = sessionmaker(autocommit=False, expire_on_commit=False, autoflush=False, bind=bind, future=True)

    _pump_queue(session_factory)

    # Refresh state after immediate promotion check
    db.expire(job)
    db.refresh(job)
    return serialize_job(db, job), True


def cancel_analysis_job(db: Session, user: WorkspaceUser, job_id: str) -> Dict[str, Any]:
    """Cancel a QUEUED analysis job owned by the current user and release its quota reservation."""
    acquire_guard(db, "analysis")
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
    _set_usage(db, job, "RELEASED")
    db.commit()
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

    with _admission(db, user):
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
        active_user = db.query(AnalysisJob).filter(AnalysisJob.owner_uid == user.uid,
            AnalysisJob.status.in_(["QUEUED", "RUNNING"])).count()
        if active_user >= get_effective_limits(user.account_type)["max_concurrent_analyses"]:
            raise HTTPException(429, "Another analysis is active for this workspace.", headers={"Retry-After": "15"})
        if running_global >= settings.global_max_concurrent_analyses or db.query(AnalysisJob).filter_by(status="QUEUED").first():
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
        reservation.status = "RUNNING"
        job = AnalysisJob(
            id=job_id,
            investigation_id=investigation.id,
            owner_uid=user.uid,
            account_type=user.account_type,
            status="RUNNING",
            stage="STARTING",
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

    factory = sessionmaker(bind=db.get_bind(), autoflush=False, expire_on_commit=False)
    return _execute(factory, job_id)
