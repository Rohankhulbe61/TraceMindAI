"""Security, path-safety, sanitization, and scoped local access utilities."""

from contextlib import contextmanager
import contextvars
import hashlib
import re
import uuid
from pathlib import Path
from typing import Optional
from fastapi import Depends, Header, HTTPException, status
from sqlalchemy.orm import Session

from app.config import settings
from app.database import get_db
from app.models.entities import AnalysisConfig


FILENAME_SAFE_RE = re.compile(r"[^A-Za-z0-9._-]+")
_DET_CTX: contextvars.ContextVar[Optional[dict]] = contextvars.ContextVar("det_id_ctx", default=None)


@contextmanager
def deterministic_id_scope(seed: str):
    """Context manager producing repeatable IDs for cross-container Vercel demo hydration."""
    token = _DET_CTX.set({"seed": seed, "counter": 0})
    try:
        yield
    finally:
        _DET_CTX.reset(token)


def generate_id(prefix: str) -> str:
    """Generate a short unique (or deterministic inside deterministic_id_scope) ID."""
    ctx = _DET_CTX.get()
    if ctx is not None:
        ctx["counter"] += 1
        digest = hashlib.sha1(f"{ctx['seed']}:{prefix}:{ctx['counter']}".encode("utf-8")).hexdigest()
        return f"{prefix}-{digest[:10].upper()}"
    return f"{prefix}-{uuid.uuid4().hex[:10].upper()}"


def sanitize_filename(filename: str) -> str:
    """Strip path segments and unsafe characters to prevent path traversal."""
    base = Path(filename or "evidence.txt").name
    cleaned = FILENAME_SAFE_RE.sub("_", base).strip("._")
    if not cleaned:
        cleaned = "evidence_file"
    return cleaned[:180]


def resolve_safe_path(base_dir: Path, *parts: str) -> Path:
    """Resolve a path strictly inside base_dir, raising ValueError on traversal."""
    base_resolved = base_dir.resolve()
    target = (base_resolved.joinpath(*parts)).resolve()
    if target != base_resolved and base_resolved not in target.parents:
        raise ValueError("Path traversal attempt detected")
    return target


def sanitize_text(value: str, max_length: int = 10000) -> str:
    """Remove null bytes and control characters while preserving newlines/tabs."""
    if not value:
        return ""
    cleaned = value.replace("\x00", "")
    cleaned = "".join(
        ch for ch in cleaned if ch in ("\n", "\r", "\t") or ord(ch) >= 32
    )
    return cleaned[:max_length]


def verify_local_access(
    x_tracemind_token: Optional[str] = Header(default=None),
    authorization: Optional[str] = Header(default=None),
    db: Session = Depends(get_db),
) -> None:
    """Enforce optional scoped local demo access token when enabled in config."""
    cfg = db.query(AnalysisConfig).filter(AnalysisConfig.id == 1).first()
    auth_active = settings.auth_enabled or (cfg is not None and cfg.local_auth_enabled)
    if not auth_active:
        return

    token = x_tracemind_token
    if not token and authorization and authorization.lower().startswith("bearer "):
        token = authorization[7:].strip()

    if token != settings.demo_access_token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Valid local demo access token required (X-TraceMind-Token).",
        )
