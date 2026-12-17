"""System health, user profile, dashboard metrics, global search, activity, notifications, demo, settings."""

from typing import List
from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.evidence import _enrich_evidence
from app.api.investigations import _enrich_investigation
from app.auth.local_workspace import WorkspaceUser, get_current_user
from app.auth.ownership import ensure_vercel_demo_if_empty
from app.database import get_db
from app.models.entities import (
    ActivityEvent,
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
from app.services.analysis_orchestrator import get_effective_config
from app.services.demo_service import load_demo_investigation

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
        "workspace_mode": "local",
        "database_backend": db_backend,
        "object_storage_backend": storage_backend,
        "durable_persistence": bool(
            (settings.is_postgres or not IS_VERCEL)
            and (settings.is_durable_object_storage or not IS_VERCEL)
        ),
        "ephemeral_fallback_active": ephemeral_runtime,
        "disclaimer": (
            "Investigative assistance prototype for local workspace use; configure authentication and "
            "access control before any public deployment."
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
    corr_count = (
        db.query(func.count(ECVEFinding.id))
        .filter(
            ECVEFinding.investigation_id.in_(inv_ids_subq),
            ECVEFinding.ecve_level == "CORRELATED_FINDING",
        )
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
        .filter(ConsistencyFinding.investigation_id.in_(inv_ids_subq))
        .scalar()
        or 0
    )
    verified_count = (
        db.query(func.count(ECVEFinding.id))
        .filter(
            ECVEFinding.investigation_id.in_(inv_ids_subq),
            ECVEFinding.review_status == "ACCEPTED",
        )
        .scalar()
        or 0
    )
    pending_count = (
        db.query(func.count(ECVEFinding.id))
        .filter(
            ECVEFinding.investigation_id.in_(inv_ids_subq),
            ECVEFinding.review_status == "PENDING",
        )
        .scalar()
        or 0
    )

    recent_inv = (
        db.query(Investigation)
        .filter(Investigation.owner_uid == uid)
        .order_by(Investigation.updated_at.desc())
        .limit(5)
        .all()
    )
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

    activity = []
    for inv in recent_inv:
        ev_c = db.query(func.count(EvidenceFile.id)).filter(EvidenceFile.investigation_id == inv.id).scalar() or 0
        tl_c = db.query(func.count(TimelineEvent.id)).filter(TimelineEvent.investigation_id == inv.id).scalar() or 0
        cf_c = db.query(func.count(ConsistencyFinding.id)).filter(ConsistencyFinding.investigation_id == inv.id).scalar() or 0
        activity.append(
            {
                "name": inv.id,
                "title": inv.title[:28],
                "evidence_files": ev_c,
                "timeline_events": tl_c,
                "inconsistencies": cf_c,
            }
        )

    # Finding distribution by ECVE level
    obs_c = (
        db.query(func.count(ECVEFinding.id))
        .filter(ECVEFinding.investigation_id.in_(inv_ids_subq), ECVEFinding.ecve_level == "OBSERVED_FACT")
        .scalar()
        or 0
    )
    hyp_c = (
        db.query(func.count(ECVEFinding.id))
        .filter(ECVEFinding.investigation_id.in_(inv_ids_subq), ECVEFinding.ecve_level == "INVESTIGATIVE_HYPOTHESIS")
        .scalar()
        or 0
    )
    finding_distribution = [
        {"name": "Observed Facts", "value": obs_c},
        {"name": "Correlated", "value": corr_count},
        {"name": "Hypotheses", "value": hyp_c},
        {"name": "Inconsistencies", "value": inc_count},
    ]

    # Review status breakdown
    rej_c = (
        db.query(func.count(ECVEFinding.id))
        .filter(ECVEFinding.investigation_id.in_(inv_ids_subq), ECVEFinding.review_status == "REJECTED")
        .scalar()
        or 0
    )
    inc_rev_c = (
        db.query(func.count(ECVEFinding.id))
        .filter(ECVEFinding.investigation_id.in_(inv_ids_subq), ECVEFinding.review_status == "INCONCLUSIVE")
        .scalar()
        or 0
    )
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
        recent_investigations=[_enrich_investigation(db, i) for i in recent_inv],
        recent_evidence=[_enrich_evidence(db, e) for e in recent_ev],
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
    res = load_demo_investigation(db, run_analysis=True, owner_uid=current_user.uid)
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
