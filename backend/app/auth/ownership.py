"""Ownership verification helpers enforcing strict per-user workspace isolation."""

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from app.models.entities import EvidenceFile, Investigation


def get_owned_investigation(db: Session, investigation_id: str, owner_uid: str) -> Investigation:
    """Fetch an investigation only if it exists AND belongs to owner_uid."""
    inv = (
        db.query(Investigation)
        .filter(Investigation.id == investigation_id, Investigation.owner_uid == owner_uid)
        .first()
    )
    if not inv:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Investigation not found or access denied.",
        )
    return inv


def get_owned_evidence(db: Session, evidence_id: str, owner_uid: str) -> EvidenceFile:
    """Fetch an evidence file only if it exists AND belongs to owner_uid."""
    ev = (
        db.query(EvidenceFile)
        .filter(EvidenceFile.id == evidence_id, EvidenceFile.owner_uid == owner_uid)
        .first()
    )
    if not ev:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Evidence file not found or access denied.",
        )
    return ev
