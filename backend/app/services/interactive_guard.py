"""Shared coordination and workspace-scoped result caching for interactive ML endpoints.

Design goals:
- Keep ordinary read-only exploration accessible even when analysis quotas are exhausted
  or GUEST_ML_ENABLED is false.
- Prevent unbounded CPU/RAM spikes from repeated GET requests (timeline semantic clustering,
  natural-language search, semantic search, gap auto-detection, narrative build, readiness).
- Coordinate concurrent interactive ML bursts across replicas using PostgreSQL session-scoped
  advisory try-locks (or a process-local semaphore on SQLite) without holding DB transactions
  open during inference.
- Scope every cache entry strictly by (owner_uid, investigation_id, cache_key) and auto-invalidate
  on data version changes or explicit invalidation.
"""

from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import hashlib
import json
import logging
import threading
from typing import Any, Dict, Optional

from fastapi import HTTPException, status
from sqlalchemy import func, text
from sqlalchemy.orm import Session

from app.config import settings
from app.models.entities import (
    ConsistencyFinding,
    ECVEFinding,
    EntityResolutionCandidate,
    EvidenceFile,
    EvidenceGap,
    EvidenceRecord,
    InteractiveCache,
    Investigation,
    TimelineEvent,
)
from app.utils.security import generate_id

logger = logging.getLogger(__name__)

_LOCAL_ML_SEMAPHORE = threading.BoundedSemaphore(1)
_INTERACTIVE_ML_LOCK_KEY = int.from_bytes(
    hashlib.sha256(b"tracemind:interactive_ml:slot:0").digest()[:8], "big", signed=True
)


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _as_utc(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def compute_cache_key(prefix: str, params: Dict[str, Any]) -> str:
    """Create a deterministic, bounded-length cache key from normalized parameters."""
    canonical = json.dumps(params, sort_keys=True, separators=(",", ":"), default=str)
    digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:32]
    return f"{prefix}:{digest}"


def compute_investigation_data_version(db: Session, investigation_id: str) -> str:
    """Compute a lightweight version token capturing analysis/evidence/review changes."""
    inv = (
        db.query(Investigation.last_analyzed_at, Investigation.updated_at)
        .filter(Investigation.id == investigation_id)
        .first()
    )
    last_analyzed = inv[0].isoformat() if inv and inv[0] else "none"
    ev_count = (
        db.query(func.count(EvidenceFile.id))
        .filter(EvidenceFile.investigation_id == investigation_id)
        .scalar()
        or 0
    )
    rec_count = (
        db.query(func.count(EvidenceRecord.id))
        .filter(EvidenceRecord.investigation_id == investigation_id)
        .scalar()
        or 0
    )
    evt_count = (
        db.query(func.count(TimelineEvent.id))
        .filter(TimelineEvent.investigation_id == investigation_id)
        .scalar()
        or 0
    )
    gap_count = (
        db.query(func.count(EvidenceGap.id))
        .filter(EvidenceGap.investigation_id == investigation_id)
        .scalar()
        or 0
    )
    ecve_count = (
        db.query(func.count(ECVEFinding.id))
        .filter(ECVEFinding.investigation_id == investigation_id)
        .scalar()
        or 0
    )
    cf_count = (
        db.query(func.count(ConsistencyFinding.id))
        .filter(ConsistencyFinding.investigation_id == investigation_id)
        .scalar()
        or 0
    )
    er_count = (
        db.query(func.count(EntityResolutionCandidate.id))
        .filter(EntityResolutionCandidate.investigation_id == investigation_id)
        .scalar()
        or 0
    )
    raw = (
        f"{last_analyzed}|ev={ev_count}|rec={rec_count}|evt={evt_count}"
        f"|gap={gap_count}|ecve={ecve_count}|cf={cf_count}|er={er_count}"
    )
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]


def get_cached_result(
    db: Session,
    *,
    owner_uid: str,
    investigation_id: str,
    cache_key: str,
    data_version: str,
) -> Optional[Dict[str, Any]]:
    """Fetch a fresh, owner-scoped cached result matching data_version, or None."""
    now = _utcnow()
    entry = (
        db.query(InteractiveCache)
        .filter(
            InteractiveCache.owner_uid == owner_uid,
            InteractiveCache.investigation_id == investigation_id,
            InteractiveCache.cache_key == cache_key,
        )
        .first()
    )
    if entry is None:
        return None
    exp = _as_utc(entry.expires_at)
    if entry.data_version != data_version or (exp is not None and exp <= now):
        return None
    return entry.payload_json


def set_cached_result(
    db: Session,
    *,
    owner_uid: str,
    investigation_id: str,
    cache_key: str,
    data_version: str,
    payload: Dict[str, Any],
    ttl_seconds: Optional[int] = None,
) -> None:
    """Upsert a workspace-owned cached result without failing caller responses on contention."""
    ttl = ttl_seconds if ttl_seconds is not None else settings.interactive_cache_ttl_seconds
    now = _utcnow()
    expires_at = now + timedelta(seconds=max(30, int(ttl)))
    try:
        existing = (
            db.query(InteractiveCache)
            .filter(
                InteractiveCache.owner_uid == owner_uid,
                InteractiveCache.investigation_id == investigation_id,
                InteractiveCache.cache_key == cache_key,
            )
            .first()
        )
        if existing is not None:
            existing.data_version = data_version
            existing.payload_json = payload
            existing.created_at = now
            existing.expires_at = expires_at
        else:
            db.add(
                InteractiveCache(
                    id=generate_id("ICH"),
                    owner_uid=owner_uid,
                    investigation_id=investigation_id,
                    cache_key=cache_key,
                    data_version=data_version,
                    payload_json=payload,
                    created_at=now,
                    expires_at=expires_at,
                )
            )
        db.commit()
    except Exception:
        db.rollback()
        logger.debug("Interactive cache upsert skipped for %s/%s", investigation_id, cache_key)


def invalidate_investigation_cache(db: Session, investigation_id: str) -> None:
    """Remove cached interactive ML results for an investigation (caller commits or flushes)."""
    db.query(InteractiveCache).filter(InteractiveCache.investigation_id == investigation_id).delete(
        synchronize_session=False
    )


@contextmanager
def acquire_interactive_ml_slot(db: Session, *, raise_on_busy: bool = True, wait_seconds: float = 0.0):
    """Coordinate interactive ML execution across processes/replicas.

    Yields True if the slot was acquired, False if busy and raise_on_busy=False.
    Uses PostgreSQL pg_try_advisory_lock on a dedicated connection when on PostgreSQL
    (so no open ORM transaction is held during inference), and a process semaphore on SQLite.
    """
    bind = db.get_bind()
    is_pg = bind.dialect.name == "postgresql"

    if is_pg:
        conn = bind.connect()
        acquired = False
        try:
            acquired = bool(
                conn.execute(
                    text("SELECT pg_try_advisory_lock(:key)"),
                    {"key": _INTERACTIVE_ML_LOCK_KEY},
                ).scalar()
            )
            if not acquired:
                if raise_on_busy:
                    raise HTTPException(
                        status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                        detail={
                            "code": "INTERACTIVE_ML_BUSY",
                            "retry_after_seconds": 5,
                            "message": "Interactive AI engine is busy processing another request. Retry in a few seconds.",
                        },
                        headers={"Retry-After": "5"},
                    )
                yield False
                return
            yield True
        finally:
            if acquired:
                try:
                    conn.execute(
                        text("SELECT pg_advisory_unlock(:key)"),
                        {"key": _INTERACTIVE_ML_LOCK_KEY},
                    )
                except Exception:
                    pass
            conn.close()
        return

    acquired = _LOCAL_ML_SEMAPHORE.acquire(blocking=wait_seconds > 0, timeout=wait_seconds or None)
    if not acquired:
        if raise_on_busy:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail={
                    "code": "INTERACTIVE_ML_BUSY",
                    "retry_after_seconds": 5,
                    "message": "Interactive AI engine is busy processing another request. Retry in a few seconds.",
                },
                headers={"Retry-After": "5"},
            )
        yield False
        return
    try:
        yield True
    finally:
        _LOCAL_ML_SEMAPHORE.release()
