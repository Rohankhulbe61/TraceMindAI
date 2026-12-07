"""Activity trail and notification persistence service."""

from typing import Optional
from sqlalchemy.orm import Session

from app.models.entities import ActivityEvent, NotificationItem
from app.utils.security import generate_id


def record_activity(
    db: Session,
    owner_uid: str,
    event_type: str,
    title: str,
    actor_email: str = "",
    investigation_id: Optional[str] = None,
    target_id: Optional[str] = None,
    notify_level: Optional[str] = None,
    notify_message: Optional[str] = None,
) -> None:
    """Persist a privacy-safe activity audit record and optional user notification."""
    act = ActivityEvent(
        id=generate_id("ACT"),
        owner_uid=owner_uid,
        investigation_id=investigation_id,
        event_type=event_type,
        title=title[:255],
        target_id=target_id,
        actor_email=actor_email,
    )
    db.add(act)

    if notify_level:
        notif = NotificationItem(
            id=generate_id("NTF"),
            owner_uid=owner_uid,
            investigation_id=investigation_id,
            level=notify_level,
            title=title[:255],
            message=(notify_message or title)[:1000],
            is_read=False,
        )
        db.add(notif)

    db.commit()
