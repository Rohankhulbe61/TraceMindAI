"""On demand Sarvam tools. Tickets bind provider jobs to their workspace owner."""
import base64
import hashlib
import hmac
import json
import os
import time
from datetime import datetime, timezone

import httpx
from fastapi import HTTPException
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.models.entities import QuotaReservation
from app.services.quota_service import acquire_guard, check_workspace, check_guest_feature_enabled
from app.utils.security import generate_id


def reserve_request(db: Session, user) -> None:
    """Count attempts across workers. This is a request cap, not a rupee balance."""
    check_guest_feature_enabled(user, "ml")
    daily_limit = max(0, int(os.environ.get("SARVAM_DAILY_REQUEST_LIMIT", "30")))
    user_limit = max(0, int(os.environ.get("SARVAM_USER_DAILY_REQUEST_LIMIT", "10")))
    now = datetime.now(timezone.utc)
    start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    try:
        acquire_guard(db, "sarvam:daily")
        check_workspace(db, user)
        q = db.query(func.count(QuotaReservation.id)).filter(
            QuotaReservation.resource_type == "SARVAM", QuotaReservation.created_at >= start)
        total = q.scalar() or 0
        own = q.filter(QuotaReservation.owner_uid == user.uid).scalar() or 0
        if total >= daily_limit or own >= user_limit:
            raise HTTPException(429, "Sarvam daily request limit reached.")
        db.add(QuotaReservation(id=generate_id("QTA"), owner_uid=user.uid, account_type=user.account_type,
            resource_type="SARVAM", status="RESERVED", units=1, created_at=now, updated_at=now))
        db.commit()
    except Exception:
        db.rollback()
        raise


def _key() -> str:
    key = os.environ.get("SARVAM_API_KEY")
    if not key:
        raise RuntimeError("Sarvam is not configured.")
    return key


def _signature(payload: str) -> str:
    return hmac.new(_key().encode(), ("tracemind-job:" + payload).encode(), hashlib.sha256).hexdigest()


def job_ticket(uid: str, kind: str, job_id: str) -> str:
    payload = base64.urlsafe_b64encode(json.dumps(
        [uid, kind, job_id, int(time.time()) + 7200], separators=(",", ":")
    ).encode()).decode()
    return payload + "." + _signature(payload)


def read_ticket(ticket: str, uid: str) -> tuple[str, str]:
    try:
        payload, signature = ticket.rsplit(".", 1)
        if not hmac.compare_digest(signature, _signature(payload)):
            raise ValueError()
        owner, kind, job_id, expires = json.loads(base64.urlsafe_b64decode(payload))
        if owner != uid or expires < time.time() or kind not in {"document", "audio"}:
            raise ValueError()
        return kind, job_id
    except (ValueError, TypeError, KeyError):
        raise ValueError("Invalid or expired job ticket.") from None


def embeddings(texts: list[str]) -> list[list[float]]:
    response = httpx.post(
        "https://api.sarvam.ai/v2/embeddings",
        headers={"api-subscription-key": _key()},
        json={"model": "embeddinggemma-2", "input": texts}, timeout=30,
    )
    response.raise_for_status()
    data = sorted(response.json()["data"], key=lambda x: x["index"])
    if len(data) != len(texts) or [x["index"] for x in data] != list(range(len(texts))):
        raise ValueError("Invalid embedding response.")
    vectors = [x["embedding"] for x in data]
    if not vectors or any(len(v) != 768 for v in vectors):
        raise ValueError("Invalid embedding dimensions.")
    return vectors
