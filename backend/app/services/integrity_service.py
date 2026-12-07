"""SHA-256 hashing and evidence integrity verification utilities."""

import hashlib
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional

from app.models.entities import EvidenceFile


def compute_sha256_bytes(data: bytes) -> str:
    """Calculate SHA-256 hex digest from raw bytes."""
    return hashlib.sha256(data).hexdigest()


def compute_sha256_file(file_path: Path) -> Optional[str]:
    """Calculate SHA-256 hex digest from a file on disk without modifying it."""
    if not file_path.exists() or not file_path.is_file():
        return None
    hasher = hashlib.sha256()
    with file_path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            hasher.update(chunk)
    return hasher.hexdigest()


def verify_evidence_integrity(evidence: EvidenceFile) -> Dict[str, Any]:
    """Verify immutable original and working copies against the recorded SHA-256."""
    orig_path = Path(evidence.original_path)
    work_path = Path(evidence.working_path)

    orig_exists = orig_path.exists() and orig_path.is_file()
    work_exists = work_path.exists() and work_path.is_file()

    orig_hash = compute_sha256_file(orig_path) if orig_exists else None
    work_hash = compute_sha256_file(work_path) if work_exists else None

    verified = bool(
        orig_exists
        and orig_hash == evidence.sha256_hash
        and (not work_exists or work_hash == evidence.sha256_hash)
    )

    return {
        "evidence_id": evidence.id,
        "original_filename": evidence.original_filename,
        "stored_sha256": evidence.sha256_hash,
        "original_copy_sha256": orig_hash,
        "working_copy_sha256": work_hash,
        "original_exists": orig_exists,
        "working_exists": work_exists,
        "integrity_verified": verified,
        "checked_at": datetime.now(timezone.utc),
        "disclaimer": (
            "Prototype integrity check comparing stored SHA-256 against local working/original "
            "copies. Not a certified forensic chain-of-custody or write-blocker acquisition."
        ),
    }
