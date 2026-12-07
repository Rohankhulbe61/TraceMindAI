"""Ownership verification helpers enforcing strict per-user workspace isolation."""

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from app.config import IS_VERCEL, settings
from app.models.entities import EvidenceFile, Investigation


def is_ephemeral_vercel_sqlite() -> bool:
    return IS_VERCEL and settings.db_url.startswith("sqlite")


def ensure_vercel_demo_if_empty(db: Session, owner_uid: str) -> None:
    """On ephemeral Vercel /tmp SQLite, auto-seed DEMO-SYNTHETIC01 when DB has no investigations."""
    if not is_ephemeral_vercel_sqlite():
        return
    has_any_inv = db.query(Investigation.id).filter(Investigation.owner_uid == owner_uid).first()
    if not has_any_inv:
        from app.services.demo_service import DEFAULT_VERCEL_DEMO_ID, ensure_demo_hydrated

        ensure_demo_hydrated(db, investigation_id=DEFAULT_VERCEL_DEMO_ID, owner_uid=owner_uid)


def get_owned_investigation(db: Session, investigation_id: str, owner_uid: str) -> Investigation:
    """Fetch an investigation only if it exists AND belongs to owner_uid."""
    inv = (
        db.query(Investigation)
        .filter(Investigation.id == investigation_id, Investigation.owner_uid == owner_uid)
        .first()
    )
    if not inv and is_ephemeral_vercel_sqlite() and investigation_id.startswith("DEMO-"):
        from app.services.demo_service import ensure_demo_hydrated

        inv = ensure_demo_hydrated(db, investigation_id=investigation_id, owner_uid=owner_uid)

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
    if not ev and is_ephemeral_vercel_sqlite():
        has_any_inv = db.query(Investigation.id).filter(Investigation.owner_uid == owner_uid).first()
        if not has_any_inv:
            from app.services.demo_service import DEFAULT_VERCEL_DEMO_ID, ensure_demo_hydrated

            ensure_demo_hydrated(db, investigation_id=DEFAULT_VERCEL_DEMO_ID, owner_uid=owner_uid)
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
