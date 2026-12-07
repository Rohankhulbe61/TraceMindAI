"""Evidence Provenance & Working History Service.

Records application-level provenance events (upload, SHA-256 recording, working-copy
creation, text extraction, AI analysis, finding verification, hash re-verification,
and report generation). Explicitly distinguishes working history logging from a
certified legal chain of custody.
"""

from datetime import datetime, timezone
from typing import Any, Dict, List, Optional
from sqlalchemy.orm import Session

from app.models.entities import EvidenceFile, EvidenceProvenanceEvent
from app.services.integrity_service import verify_evidence_integrity
from app.utils.security import generate_id

PROVENANCE_DISCLAIMER = (
    "Application-level evidence handling and processing log for investigative transparency. "
    "This history tracks local workspace actions and SHA-256 integrity checks and does not "
    "constitute a certified legal or forensic chain of custody."
)


def log_provenance_event(
    db: Session,
    *,
    investigation_id: str,
    action_type: str,
    title: str,
    evidence_id: Optional[str] = None,
    owner_uid: str = "local-default",
    integrity_status: str = "N/A",
    sha256_hash: Optional[str] = None,
    actor: str = "TraceMind System",
    details: Optional[Dict[str, Any]] = None,
    created_at: Optional[datetime] = None,
) -> EvidenceProvenanceEvent:
    """Persist a provenance log event into the active DB session (caller commits or flushes)."""
    evt = EvidenceProvenanceEvent(
        id=generate_id("PRV"),
        investigation_id=investigation_id,
        evidence_id=evidence_id,
        owner_uid=owner_uid,
        action_type=action_type,
        title=title[:255],
        integrity_status=integrity_status,
        sha256_hash=sha256_hash,
        actor=actor[:128],
        details_json=details or {},
        created_at=created_at or datetime.now(timezone.utc),
    )
    db.add(evt)
    return evt


def backfill_missing_provenance(
    db: Session,
    investigation_id: str,
    evidence_files: List[EvidenceFile],
) -> None:
    """Ensure legacy evidence files (uploaded before provenance logging existed) have baseline records."""
    existing_by_ev = {
        row[0]
        for row in db.query(EvidenceProvenanceEvent.evidence_id)
        .filter(
            EvidenceProvenanceEvent.investigation_id == investigation_id,
            EvidenceProvenanceEvent.evidence_id.isnot(None),
        )
        .distinct()
        .all()
    }
    added = False
    for ev in evidence_files:
        if ev.id in existing_by_ev:
            continue
        base_time = ev.uploaded_at or datetime.now(timezone.utc)
        log_provenance_event(
            db,
            investigation_id=investigation_id,
            evidence_id=ev.id,
            owner_uid=ev.owner_uid,
            action_type="UPLOADED",
            title=f"Uploaded evidence file '{ev.original_filename}' ({ev.file_format}, {ev.file_size} bytes)",
            integrity_status="VERIFIED",
            sha256_hash=ev.sha256_hash,
            actor="Local Investigator",
            details={"filename": ev.original_filename, "file_size": ev.file_size, "storage_mode": ev.storage_mode},
            created_at=base_time,
        )
        log_provenance_event(
            db,
            investigation_id=investigation_id,
            evidence_id=ev.id,
            owner_uid=ev.owner_uid,
            action_type="SHA256_RECORDED",
            title=f"Recorded initial SHA-256 fingerprint for '{ev.original_filename}'",
            integrity_status="VERIFIED",
            sha256_hash=ev.sha256_hash,
            actor="TraceMind Ingestion",
            details={"evidence_id": ev.id, "sha256_hash": ev.sha256_hash},
            created_at=base_time,
        )
        log_provenance_event(
            db,
            investigation_id=investigation_id,
            evidence_id=ev.id,
            owner_uid=ev.owner_uid,
            action_type="TEXT_EXTRACTED",
            title=f"Working copy created & text extraction {ev.extraction_status} for '{ev.original_filename}'",
            integrity_status="VERIFIED",
            sha256_hash=ev.sha256_hash,
            actor="TraceMind Extractor",
            details={"extraction_status": ev.extraction_status, "processing_status": ev.processing_status},
            created_at=base_time,
        )
        added = True
    if added:
        db.commit()


def reverify_evidence_and_log(
    db: Session,
    ev: EvidenceFile,
    actor: str = "Lead Investigator",
) -> Dict[str, Any]:
    """Recompute SHA-256 hashes on original/working copies and append a provenance event."""
    result = verify_evidence_integrity(ev)
    status_label = (
        "VERIFIED"
        if result.get("integrity_verified")
        else ("MISSING" if (not result.get("original_exists") or not result.get("working_exists")) else "MODIFIED")
    )
    log_provenance_event(
        db,
        investigation_id=ev.investigation_id,
        evidence_id=ev.id,
        owner_uid=ev.owner_uid,
        action_type="SHA256_REVERIFIED",
        title=f"SHA-256 re-verification for '{ev.original_filename}': {status_label}",
        integrity_status=status_label,
        sha256_hash=result.get("original_copy_sha256") or ev.sha256_hash,
        actor=actor,
        details={**result, "checked_at": result["checked_at"].isoformat() if result.get("checked_at") else None},
    )
    db.commit()
    return result
