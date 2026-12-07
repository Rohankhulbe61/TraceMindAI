"""Local investigator workspace context dependency for FastAPI."""

from dataclasses import dataclass
from fastapi import Depends
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.database import get_db
from app.models.entities import UserProfile


LOCAL_WORKSPACE_UID = "local-default"


@dataclass
class WorkspaceUser:
    uid: str = LOCAL_WORKSPACE_UID
    email: str = "investigator@local.tracemind"
    name: str = "Lead Investigator"
    picture: str = ""


def ensure_local_workspace_profile(db: Session) -> UserProfile:
    """Idempotently fetch or create the local-default UserProfile safely under concurrency."""
    profile = db.query(UserProfile).filter(UserProfile.uid == LOCAL_WORKSPACE_UID).first()
    if profile is not None:
        return profile

    profile = UserProfile(
        uid=LOCAL_WORKSPACE_UID,
        email="investigator@local.tracemind",
        display_name="Lead Investigator",
        photo_url="",
        workspace_name="Digital Forensics Workspace",
        role="Cybercrime Investigator",
        storage_mode="LOCAL",
        theme_preference="dark",
        onboarding_completed=True,
    )
    db.add(profile)
    try:
        db.commit()
        db.refresh(profile)
        return profile
    except IntegrityError:
        db.rollback()
        existing = db.query(UserProfile).filter(UserProfile.uid == LOCAL_WORKSPACE_UID).first()
        if existing is not None:
            return existing
        raise


def get_current_user(db: Session = Depends(get_db)) -> WorkspaceUser:
    """Provide the local investigator workspace profile directly without login."""
    profile = ensure_local_workspace_profile(db)
    return WorkspaceUser(
        uid=profile.uid,
        email=profile.email,
        name=profile.display_name or "Lead Investigator",
        picture=profile.photo_url or "",
    )
