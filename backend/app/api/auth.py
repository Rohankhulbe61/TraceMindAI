"""Authentication session, guest lifecycle, usage metrics, and admin cleanup endpoints."""

from datetime import datetime, timezone
import hmac
from typing import Optional

from fastapi import APIRouter, Depends, Header, HTTPException, Query, status
from sqlalchemy.orm import Session

from app.auth.local_workspace import WorkspaceUser, get_current_user
from app.config import settings
from app.database import get_db
from app.models.entities import GuestWorkspace, UserProfile
from app.schemas.schemas import AuthSessionResponse, UsageSummaryResponse, UserProfileResponse
from app.services.cleanup_service import cleanup_expired_guests, cleanup_guest_workspace
from app.services.quota_service import get_usage_summary

router = APIRouter(prefix="/api", tags=["Auth & Quotas"])


@router.get("/auth/session", response_model=AuthSessionResponse)
def get_auth_session(
    db: Session = Depends(get_db),
    current_user: WorkspaceUser = Depends(get_current_user),
):
    profile = db.query(UserProfile).filter(UserProfile.uid == current_user.uid).first()
    usage = get_usage_summary(db, current_user)
    return AuthSessionResponse(
        uid=current_user.uid,
        email=current_user.email,
        name=current_user.name,
        account_type=current_user.account_type,
        is_anonymous=current_user.is_anonymous,
        workspace_expires_at=current_user.workspace_expires_at,
        privacy_acknowledged=current_user.privacy_acknowledged,
        profile=UserProfileResponse.model_validate(profile),
        usage=usage,
    )


@router.post("/auth/guest/acknowledge")
def acknowledge_guest_privacy(
    db: Session = Depends(get_db),
    current_user: WorkspaceUser = Depends(get_current_user),
):
    if current_user.account_type != "guest":
        return {"privacy_acknowledged": True, "account_type": current_user.account_type}

    gw = db.query(GuestWorkspace).filter(GuestWorkspace.uid == current_user.uid).first()
    if gw is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Guest workspace not found.")
    if not gw.privacy_acknowledged:
        gw.privacy_acknowledged = True
        gw.privacy_acknowledged_at = datetime.now(timezone.utc)
        db.commit()
    return {
        "privacy_acknowledged": True,
        "privacy_acknowledged_at": gw.privacy_acknowledged_at,
        "account_type": "guest",
    }


@router.delete("/auth/guest/workspace")
def delete_own_guest_workspace(
    db: Session = Depends(get_db),
    current_user: WorkspaceUser = Depends(get_current_user),
):
    if current_user.account_type != "guest":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only temporary guest workspaces can be self-deleted via this endpoint.",
        )
    res = cleanup_guest_workspace(
        db,
        current_user.uid,
        dry_run=False,
        delete_auth_user=False,
        reason="USER_DELETED",
    )
    if res["status"] in {"SKIPPED_ACTIVE_JOB", "SKIPPED_ACTIVE_OPERATION"}:
        detail_msg = (
            "An ML analysis job is currently running in this workspace. Wait for completion before deleting."
            if res["status"] == "SKIPPED_ACTIVE_JOB"
            else "Another operation (upload, import, or report export) is in progress. Please retry momentarily."
        )
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=detail_msg,
        )
    if res["status"] == "PARTIAL_FAILURE":
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Workspace cleanup encountered a storage error; please retry.",
        )
    return res


@router.get("/usage", response_model=UsageSummaryResponse)
def get_workspace_usage(
    db: Session = Depends(get_db),
    current_user: WorkspaceUser = Depends(get_current_user),
):
    return get_usage_summary(db, current_user)


@router.post("/admin/cleanup-guests")
def run_scheduled_guest_cleanup(
    dry_run: bool = Query(default=False),
    delete_auth_users: bool = Query(default=False),
    x_admin_cleanup_key: Optional[str] = Header(default=None),
    db: Session = Depends(get_db),
):
    configured_key = (settings.admin_cleanup_key or "").strip()
    if not configured_key:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Admin cleanup key is not configured.",
        )
    if not x_admin_cleanup_key or not hmac.compare_digest(x_admin_cleanup_key.strip(), configured_key):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Invalid admin cleanup credential.",
        )
    return cleanup_expired_guests(db, dry_run=dry_run, delete_auth_users=delete_auth_users)
