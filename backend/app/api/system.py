"""System health, user profile, dashboard metrics, global search, activity, notifications, demo, settings."""

from datetime import datetime, timedelta, timezone
import threading
from typing import List
from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.evidence import _enrich_evidence_list
from app.api.investigations import _investigation_counts, _response as _inv_response
from app.auth.local_workspace import WorkspaceUser, get_current_user
from app.auth.ownership import ensure_vercel_demo_if_empty
from app.database import get_db
from app.models.entities import (
    ActivityEvent,
    AnalysisJob,
    ConsistencyFinding,
    ECVEFinding,
    EvidenceFile,
    EvidenceRecord,
    ExtractedEntity,
    Investigation,
    NotificationItem,
    TimelineEvent,
    UserProfile,
)
from app.schemas.schemas import (
    ActivityEventResponse,
    AnalysisConfigResponse,
    AnalysisConfigUpdate,
    DashboardMetricsResponse,
    ECVEFindingResponse,
    GlobalSearchHit,
    GlobalSearchResponse,
    NotificationItemResponse,
    UserProfileResponse,
    UserProfileUpdate,
)
from app.services.activity_service import record_activity
from app.services.analysis_job_service import execute_analysis_sync
from app.services.analysis_orchestrator import get_effective_config
from app.services.demo_service import load_demo_investigation
from pathlib import Path
from app.services.quota_service import (
    check_guest_feature_enabled,
    enforce_investigation_creation_quota,
    enforce_upload_quota,
    workspace_operation,
)

_DEMO_USER_LOCKS_GUARD = threading.Lock()
_DEMO_USER_LOCKS: dict[str, threading.Lock] = {}

router = APIRouter(prefix="/api", tags=["System"])


@router.get("/health")
def health_check():
    from app.config import IS_VERCEL, settings

    db_backend = "postgresql" if settings.is_postgres else "sqlite"
    storage_backend = settings.active_object_storage_backend
    ephemeral_runtime = bool(IS_VERCEL and not settings.is_postgres)
    return {
        "status": "healthy",
        "service": "TraceMind AI Backend",
        "version": "2.0.0",
        "workspace_mode": "supabase-auth",
        "auth_configured": settings.is_auth_configured,
        "guest_mode_enabled": settings.guest_mode_enabled,
        "image_ocr_enabled": settings.image_ocr_enabled,
        "database_backend": db_backend,
        "object_storage_backend": storage_backend,
        "durable_persistence": bool(
            (settings.is_postgres or not IS_VERCEL)
            and (settings.is_durable_object_storage or not IS_VERCEL)
        ),
        "ephemeral_fallback_active": ephemeral_runtime,
        "disclaimer": (
            "TraceMind AI investigative assistance prototype. Authentication and workspace "
            "isolation are enforced on all protected routes."
        ),
    }


@router.get("/profile", response_model=UserProfileResponse)
def get_user_profile(
    db: Session = Depends(get_db),
    current_user: WorkspaceUser = Depends(get_current_user),
):
    profile = db.query(UserProfile).filter(UserProfile.uid == current_user.uid).first()
    return UserProfileResponse.model_validate(profile)


@router.put("/profile", response_model=UserProfileResponse)
def update_user_profile(
    payload: UserProfileUpdate,
    db: Session = Depends(get_db),
    current_user: WorkspaceUser = Depends(get_current_user),
):
    profile = db.query(UserProfile).filter(UserProfile.uid == current_user.uid).first()
    if payload.workspace_name is not None:
        profile.workspace_name = payload.workspace_name.strip()
    if payload.role is not None:
        profile.role = payload.role.strip()
    if payload.storage_mode is not None:
        profile.storage_mode = payload.storage_mode
    if payload.theme_preference is not None:
        profile.theme_preference = payload.theme_preference
    if payload.onboarding_completed is not None:
        profile.onboarding_completed = payload.onboarding_completed
    if payload.weight_semantic is not None:
        profile.weight_semantic = payload.weight_semantic
    if payload.weight_entity is not None:
        profile.weight_entity = payload.weight_entity
    if payload.weight_temporal is not None:
        profile.weight_temporal = payload.weight_temporal
    if payload.correlation_threshold is not None:
        profile.correlation_threshold = payload.correlation_threshold
    if payload.default_timezone is not None:
        profile.default_timezone = payload.default_timezone

    db.commit()
    db.refresh(profile)
    return UserProfileResponse.model_validate(profile)


@router.get("/dashboard", response_model=DashboardMetricsResponse)
def get_dashboard_metrics(
    db: Session = Depends(get_db),
    current_user: WorkspaceUser = Depends(get_current_user),
):
    uid = current_user.uid
    ensure_vercel_demo_if_empty(db, uid)
    inv_ids_subq = select(Investigation.id).where(Investigation.owner_uid == uid)

    total_inv = db.query(func.count(Investigation.id)).filter(Investigation.owner_uid == uid).scalar() or 0
    total_ev = db.query(func.count(EvidenceFile.id)).filter(EvidenceFile.owner_uid == uid).scalar() or 0
    total_rec = (
        db.query(func.count(EvidenceRecord.id))
        .filter(EvidenceRecord.investigation_id.in_(inv_ids_subq))
        .scalar()
        or 0
    )
    tl_count = (
        db.query(func.count(TimelineEvent.id))
        .filter(TimelineEvent.investigation_id.in_(inv_ids_subq))
        .scalar()
        or 0
    )
    inc_count = (
        db.query(func.count(ConsistencyFinding.id))
        .filter(ConsistencyFinding.investigation_id.in_(inv_ids_subq), ConsistencyFinding.review_status == "PENDING",
                ~ConsistencyFinding.title.startswith("RESOLVED_BY_CORRECTION"))
        .scalar()
        or 0
    )

    # Single grouped query for all ECVE level & review status counts
    ecve_rows = (
        db.query(ECVEFinding.ecve_level, ECVEFinding.review_status, func.count(ECVEFinding.id))
        .filter(ECVEFinding.investigation_id.in_(inv_ids_subq))
        .group_by(ECVEFinding.ecve_level, ECVEFinding.review_status)
        .all()
    )
    corr_count = sum(cnt for lvl, _, cnt in ecve_rows if lvl == "CORRELATED_FINDING")
    obs_c = sum(cnt for lvl, _, cnt in ecve_rows if lvl == "OBSERVED_FACT")
    hyp_c = sum(cnt for lvl, _, cnt in ecve_rows if lvl == "INVESTIGATIVE_HYPOTHESIS")
    verified_count = sum(cnt for _, st, cnt in ecve_rows if st == "ACCEPTED")
    pending_count = sum(cnt for _, st, cnt in ecve_rows if st == "PENDING")
    pending_count -= db.query(ECVEFinding).filter(
        ECVEFinding.investigation_id.in_(inv_ids_subq), ECVEFinding.review_status == "PENDING",
        ECVEFinding.score_breakdown_json["label"].as_string() == "explained").count()
    rej_c = sum(cnt for _, st, cnt in ecve_rows if st == "REJECTED")
    inc_rev_c = sum(cnt for _, st, cnt in ecve_rows if st == "INCONCLUSIVE")

    recent_inv_rows = (
        _investigation_counts(db)
        .filter(Investigation.owner_uid == uid)
        .order_by(Investigation.updated_at.desc())
        .limit(5)
        .all()
    )
    recent_inv_ids = [row[0].id for row in recent_inv_rows]
    recent_ev = (
        db.query(EvidenceFile)
        .filter(EvidenceFile.owner_uid == uid)
        .order_by(EvidenceFile.uploaded_at.desc())
        .limit(6)
        .all()
    )
    attention_findings = (
        db.query(ECVEFinding)
        .filter(
            ECVEFinding.investigation_id.in_(inv_ids_subq),
            ECVEFinding.review_status == "PENDING",
            ECVEFinding.ecve_level.in_(["INVESTIGATIVE_HYPOTHESIS", "CORRELATED_FINDING"]),
        )
        .order_by(ECVEFinding.created_at.desc())
        .limit(8)
        .all()
    )

    tl_by_inv = (
        dict(
            db.query(TimelineEvent.investigation_id, func.count(TimelineEvent.id))
            .filter(TimelineEvent.investigation_id.in_(recent_inv_ids))
            .group_by(TimelineEvent.investigation_id)
            .all()
        )
        if recent_inv_ids
        else {}
    )
    cf_by_inv = (
        dict(
            db.query(ConsistencyFinding.investigation_id, func.count(ConsistencyFinding.id))
            .filter(ConsistencyFinding.investigation_id.in_(recent_inv_ids))
            .group_by(ConsistencyFinding.investigation_id)
            .all()
        )
        if recent_inv_ids
        else {}
    )
    activity = [
        {
            "name": inv.id,
            "title": inv.title[:28],
            "evidence_files": int(ev_c or 0),
            "timeline_events": int(tl_by_inv.get(inv.id, 0)),
            "inconsistencies": int(cf_by_inv.get(inv.id, 0)),
        }
        for inv, ev_c, _, _, _ in recent_inv_rows
    ]

    finding_distribution = [
        {"name": "Observed Facts", "value": obs_c},
        {"name": "Correlated", "value": corr_count},
        {"name": "Hypotheses", "value": hyp_c},
        {"name": "Inconsistencies", "value": inc_count},
    ]

    review_status_breakdown = [
        {"name": "Pending", "value": pending_count},
        {"name": "Accepted", "value": verified_count},
        {"name": "Inconclusive", "value": inc_rev_c},
        {"name": "Rejected", "value": rej_c},
    ]

    recent_act = (
        db.query(ActivityEvent)
        .filter(ActivityEvent.owner_uid == uid)
        .order_by(ActivityEvent.created_at.desc())
        .limit(12)
        .all()
    )

    return DashboardMetricsResponse(
        total_investigations=total_inv,
        uploaded_evidence_files=total_ev,
        processed_evidence_records=total_rec,
        potentially_correlated_records=corr_count,
        timeline_events=tl_count,
        inconsistencies_requiring_review=inc_count,
        verified_findings=verified_count,
        pending_reviews=pending_count,
        recent_investigations=[_inv_response(*row) for row in recent_inv_rows],
        recent_evidence=_enrich_evidence_list(db, recent_ev),
        findings_requiring_attention=[ECVEFindingResponse.model_validate(f) for f in attention_findings],
        activity_timeline=activity,
        finding_distribution=finding_distribution,
        review_status_breakdown=review_status_breakdown,
        recent_activity=[ActivityEventResponse.model_validate(a) for a in recent_act],
    )


@router.get("/search", response_model=GlobalSearchResponse)
def global_search(
    q: str = Query(..., min_length=1, max_length=200),
    db: Session = Depends(get_db),
    current_user: WorkspaceUser = Depends(get_current_user),
):
    uid = current_user.uid
    like_term = f"%{q.strip()}%"
    inv_ids_subq = select(Investigation.id).where(Investigation.owner_uid == uid)
    hits: List[GlobalSearchHit] = []

    for inv in (
        db.query(Investigation)
        .filter(
            Investigation.owner_uid == uid,
            (Investigation.title.ilike(like_term) | Investigation.id.ilike(like_term) | Investigation.description.ilike(like_term)),
        )
        .limit(5)
        .all()
    ):
        hits.append(
            GlobalSearchHit(
                category="INVESTIGATION",
                id=inv.id,
                investigation_id=inv.id,
                title=inv.title,
                subtitle=f"Investigation {inv.id} • {inv.status}",
                route="/investigations",
            )
        )

    for ev in (
        db.query(EvidenceFile)
        .filter(
            EvidenceFile.owner_uid == uid,
            (EvidenceFile.original_filename.ilike(like_term) | EvidenceFile.sha256_hash.ilike(like_term)),
        )
        .limit(6)
        .all()
    ):
        hits.append(
            GlobalSearchHit(
                category="EVIDENCE",
                id=ev.id,
                investigation_id=ev.investigation_id,
                title=ev.original_filename,
                subtitle=f"{ev.file_format} • {ev.investigation_id}",
                route="/evidence",
            )
        )

    for ent in (
        db.query(ExtractedEntity)
        .filter(
            ExtractedEntity.investigation_id.in_(inv_ids_subq),
            ExtractedEntity.value.ilike(like_term),
        )
        .limit(6)
        .all()
    ):
        hits.append(
            GlobalSearchHit(
                category="ENTITY",
                id=ent.id,
                investigation_id=ent.investigation_id,
                title=f"{ent.entity_type}: {ent.value}",
                subtitle=f"Found in {ent.page_or_row} • {ent.investigation_id}",
                route="/intelligence",
            )
        )

    for fnd in (
        db.query(ECVEFinding)
        .filter(
            ECVEFinding.investigation_id.in_(inv_ids_subq),
            (ECVEFinding.title.ilike(like_term) | ECVEFinding.extracted_information.ilike(like_term)),
        )
        .limit(6)
        .all()
    ):
        hits.append(
            GlobalSearchHit(
                category="FINDING",
                id=fnd.id,
                investigation_id=fnd.investigation_id,
                title=fnd.title,
                subtitle=f"{fnd.ecve_level} • {fnd.review_status}",
                route="/verification",
            )
        )

    for evt in (
        db.query(TimelineEvent)
        .filter(
            TimelineEvent.investigation_id.in_(inv_ids_subq),
            TimelineEvent.description.ilike(like_term),
        )
        .limit(5)
        .all()
    ):
        hits.append(
            GlobalSearchHit(
                category="TIMELINE_EVENT",
                id=evt.id,
                investigation_id=evt.investigation_id,
                title=evt.description[:90],
                subtitle=f"{evt.original_timestamp or 'Missing TS'} • {evt.source_filename}",
                route="/chronotrace",
            )
        )

    return GlobalSearchResponse(query=q, hits=hits)


@router.get("/activity", response_model=List[ActivityEventResponse])
def list_activity(
    limit: int = Query(default=40, ge=1, le=200),
    db: Session = Depends(get_db),
    current_user: WorkspaceUser = Depends(get_current_user),
):
    items = (
        db.query(ActivityEvent)
        .filter(ActivityEvent.owner_uid == current_user.uid)
        .order_by(ActivityEvent.created_at.desc())
        .limit(limit)
        .all()
    )
    return [ActivityEventResponse.model_validate(a) for a in items]


@router.get("/notifications", response_model=List[NotificationItemResponse])
def list_notifications(
    db: Session = Depends(get_db),
    current_user: WorkspaceUser = Depends(get_current_user),
):
    items = (
        db.query(NotificationItem)
        .filter(NotificationItem.owner_uid == current_user.uid)
        .order_by(NotificationItem.created_at.desc())
        .limit(30)
        .all()
    )
    return [NotificationItemResponse.model_validate(n) for n in items]


@router.post("/notifications/read")
def mark_notifications_read(
    db: Session = Depends(get_db),
    current_user: WorkspaceUser = Depends(get_current_user),
):
    db.query(NotificationItem).filter(
        NotificationItem.owner_uid == current_user.uid,
        NotificationItem.is_read == False,  # noqa: E712
    ).update({"is_read": True})
    db.commit()
    return {"status": "ok"}


@router.post("/demo/load")
def load_demo_dataset(
    db: Session = Depends(get_db),
    current_user: WorkspaceUser = Depends(get_current_user),
):
    check_guest_feature_enabled(current_user, "uploads")
    check_guest_feature_enabled(current_user, "ml")

    with _DEMO_USER_LOCKS_GUARD:
        user_lock = _DEMO_USER_LOCKS.setdefault(current_user.uid, threading.Lock())

    if not user_lock.acquire(blocking=False):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": "DEMO_LOAD_IN_PROGRESS",
                "message": "Synthetic demo dataset load is already in progress for your workspace.",
            },
        )
    try:
        # Prevent rapid duplicate demo creation when a demo was just loaded or is currently analyzing
        active_demo_job = (
            db.query(AnalysisJob)
            .join(Investigation, AnalysisJob.investigation_id == Investigation.id)
            .filter(
                AnalysisJob.owner_uid == current_user.uid,
                Investigation.is_demo.is_(True),
                AnalysisJob.status.in_(["QUEUED", "RUNNING"]),
            )
            .first()
        )
        if active_demo_job is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={
                    "code": "DEMO_LOAD_IN_PROGRESS",
                    "message": "A demonstration analysis is already running in your workspace.",
                },
            )

        with workspace_operation(db, current_user, "DEMO_LOAD"):
            enforce_investigation_creation_quota(db, current_user)
            # Ingest demo investigation without running ML yet, then execute via quota-protected job service
            res = load_demo_investigation(db, run_analysis=False, owner_uid=current_user.uid,
                before_ingest=lambda inv_id, count, size: enforce_upload_quota(db, current_user, inv_id, count, size))
            inv = (
                db.query(Investigation)
                .filter(Investigation.id == res["investigation_id"], Investigation.owner_uid == current_user.uid)
                .first()
            )
            try:
                analysis_summary = execute_analysis_sync(db, current_user, inv)
            except Exception:
                # Clean up the newly created demo investigation & files if quota/capacity blocked analysis
                if inv is not None:
                    ev_rows = db.query(EvidenceFile).filter(EvidenceFile.investigation_id == inv.id).all()
                    cloud_refs = [ev.cloud_storage_path for ev in ev_rows if ev.cloud_storage_path]
                    disk_paths = [p for ev in ev_rows for p in (ev.original_path, ev.working_path) if p]
                    db.delete(inv)
                    db.commit()
                    from app.services.storage_service import delete_object_pair
                    for ref in cloud_refs:
                        try:
                            delete_object_pair(ref)
                        except Exception:
                            pass
                    for raw_p in disk_paths:
                        try:
                            Path(raw_p).unlink(missing_ok=True)
                        except OSError:
                            pass
                raise

        res["analysis"] = analysis_summary
        record_activity(
            db,
            owner_uid=current_user.uid,
            event_type="DEMO_LOADED",
            title=f"Loaded synthetic demonstration investigation {res['investigation_id']}",
            actor_email=current_user.email,
            investigation_id=res["investigation_id"],
            target_id=res["investigation_id"],
            notify_level="info",
            notify_message="Synthetic demonstration dataset ingested and analyzed.",
        )
        return res
    finally:
        user_lock.release()


@router.get("/settings", response_model=AnalysisConfigResponse)
def get_settings(
    db: Session = Depends(get_db),
    current_user: WorkspaceUser = Depends(get_current_user),
):
    profile = db.query(UserProfile).filter(UserProfile.uid == current_user.uid).first()
    cfg = get_effective_config(db)
    return AnalysisConfigResponse(
        weight_semantic=profile.weight_semantic if profile else cfg.weight_semantic,
        weight_entity=profile.weight_entity if profile else cfg.weight_entity,
        weight_temporal=profile.weight_temporal if profile else cfg.weight_temporal,
        correlation_threshold=profile.correlation_threshold if profile else cfg.correlation_threshold,
        default_timezone=profile.default_timezone if profile else cfg.default_timezone,
        local_auth_enabled=cfg.local_auth_enabled,
    )


@router.put("/settings", response_model=AnalysisConfigResponse)
def update_settings(
    payload: AnalysisConfigUpdate,
    db: Session = Depends(get_db),
    current_user: WorkspaceUser = Depends(get_current_user),
):
    profile = db.query(UserProfile).filter(UserProfile.uid == current_user.uid).first()
    cfg = get_effective_config(db)
    if payload.weight_semantic is not None:
        profile.weight_semantic = payload.weight_semantic
    if payload.weight_entity is not None:
        profile.weight_entity = payload.weight_entity
    if payload.weight_temporal is not None:
        profile.weight_temporal = payload.weight_temporal
    if payload.correlation_threshold is not None:
        profile.correlation_threshold = payload.correlation_threshold
    if payload.default_timezone is not None:
        profile.default_timezone = payload.default_timezone
    db.commit()
    db.refresh(profile)
    return AnalysisConfigResponse(
        weight_semantic=profile.weight_semantic,
        weight_entity=profile.weight_entity,
        weight_temporal=profile.weight_temporal,
        correlation_threshold=profile.correlation_threshold,
        default_timezone=profile.default_timezone,
        local_auth_enabled=cfg.local_auth_enabled,
    )
