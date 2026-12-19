"""Security, path-safety, and sanitization utilities."""

from contextlib import contextmanager
import contextvars
import hashlib
import re
import uuid
from pathlib import Path
from typing import Optional


FILENAME_SAFE_RE = re.compile(r"[^A-Za-z0-9._-]+")
_DET_CTX: contextvars.ContextVar[Optional[dict]] = contextvars.ContextVar("det_id_ctx", default=None)


@contextmanager
def deterministic_id_scope(seed: str):
    """Context manager producing repeatable IDs scoped to a unique seed."""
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
