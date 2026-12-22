"""Optional OCR review and owner-scoped historical identifier links."""
from datetime import datetime, timezone
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.auth.local_workspace import WorkspaceUser, get_current_user
from app.auth.ownership import get_owned_evidence, get_owned_investigation
from app.config import settings
from app.database import get_db
from app.models.entities import (EvidenceRecord, HistoricalLink, IdentifierObservation,
                                 OcrObservation, OcrWork)
from app.services.historical_links import index_case, serialize, visible_links

router = APIRouter(prefix="/api/evidence-extensions", tags=["Evidence extensions"])


def require_links(user):
    if not settings.historical_case_linking_enabled or user.account_type == "guest":
        raise HTTPException(404, "Historical linking unavailable.")


def require_ocr():
    if not settings.image_ocr_enabled:
        raise HTTPException(404, "Image OCR unavailable.")


@router.get("/capabilities")
def capabilities(user: WorkspaceUser = Depends(get_current_user)):
    return {"image_ocr": settings.image_ocr_enabled,
            "historical_linking": settings.historical_case_linking_enabled and user.account_type != "guest"}


@router.get("/ocr/{evidence_id}")
def ocr_details(evidence_id: str, db: Session = Depends(get_db),
                user: WorkspaceUser = Depends(get_current_user)):
    require_ocr()
    ev = get_owned_evidence(db, evidence_id, user.uid)
    job = db.query(OcrWork).filter_by(evidence_id=evidence_id).first()
    if not job:
        raise HTTPException(404, "No OCR job for this evidence.")
    obs = db.query(OcrObservation).filter_by(work_id=job.id).order_by(OcrObservation.id).limit(2000).all()
    return {"status": job.status, "error": job.error,
            "analysis_stale": bool((ev.metadata_json or {}).get("analysis_stale")), "observations": [
        {"id": o.id, "record_id": o.record_id, "text": o.original_text,
         "correction": o.corrected_text, "confidence": o.confidence,
         "provenance": o.provenance, "history": o.review_history} for o in obs]}


class Correction(BaseModel):
    text: str = Field(min_length=1, max_length=4000)
    reason: str = Field(min_length=1, max_length=1000)


@router.post("/ocr/{evidence_id}/{observation_id}/correct")
def correct_ocr(evidence_id: str, observation_id: str, payload: Correction,
                db: Session = Depends(get_db), user: WorkspaceUser = Depends(get_current_user)):
    require_ocr()
    ev = get_owned_evidence(db, evidence_id, user.uid)
    o = db.query(OcrObservation).filter_by(id=observation_id, evidence_id=evidence_id).first()
    if not o:
        raise HTTPException(404, "Observation not found.")
    o.review_history = [*(o.review_history or []), {"previous": o.corrected_text,
        "text": payload.text, "reason": payload.reason, "reviewer": user.uid}]
    o.corrected_text = payload.text
    rec = db.get(EvidenceRecord, o.record_id)
    rec.content = "Reviewer transcription of displayed text: " + payload.text
    rec.embedding_json = None
    rec.embedding_model = None
    rec.structured_json = {**(rec.structured_json or {}), "review_corrected": True}
    # Keep original OCR and prior link decisions as history, but hide obsolete suggestions.
    ids = [x[0] for x in db.query(IdentifierObservation.id).filter_by(record_id=rec.id).all()]
    if ids:
        db.query(HistoricalLink).filter((HistoricalLink.left_observation_id.in_(ids)) |
            (HistoricalLink.right_observation_id.in_(ids))).update(
                {"status": "STALE"}, synchronize_session=False)
        db.query(IdentifierObservation).filter(IdentifierObservation.id.in_(ids)).update(
            {"active": False}, synchronize_session=False)
    from app.utils.security import generate_id
    ev.metadata_json = {**(ev.metadata_json or {}), "analysis_stale": True, "analysis_revision": generate_id("REV")}
    db.commit()
    return {"status": "CORRECTED", "analysis_stale": True}


@router.get("/links/{investigation_id}")
def links(investigation_id: str, limit: int = Query(50, ge=1, le=100),
          offset: int = Query(0, ge=0), db: Session = Depends(get_db),
          user: WorkspaceUser = Depends(get_current_user)):
    require_links(user)
    inv = get_owned_investigation(db, investigation_id, user.uid)
    return [serialize(row) for row in visible_links(db, inv, limit, offset)]


@router.post("/index/{investigation_id}")
def index(investigation_id: str, after: str = "", db: Session = Depends(get_db),
          user: WorkspaceUser = Depends(get_current_user)):
    require_links(user)
    inv = get_owned_investigation(db, investigation_id, user.uid)
    records = (db.query(EvidenceRecord).filter(EvidenceRecord.investigation_id == inv.id,
               EvidenceRecord.id > after).order_by(EvidenceRecord.id).limit(200).all())
    index_case(db, inv, records)
    db.commit()
    return {"processed": len(records), "next_cursor": records[-1].id if len(records) == 200 else None}


class Decision(BaseModel):
    status: str
    notes: str = Field(default="", max_length=1000)


@router.post("/links/{investigation_id}/{link_id}")
def review(investigation_id: str, link_id: str, payload: Decision,
           db: Session = Depends(get_db), user: WorkspaceUser = Depends(get_current_user)):
    require_links(user)
    inv = get_owned_investigation(db, investigation_id, user.uid)
    if payload.status not in {"ACCEPTED", "REJECTED"}:
        raise HTTPException(400, "Invalid review status.")
    # Recheck both source owners before allowing a decision.
    rows = visible_links(db, inv, 1, 0, link_id)
    row = next((r for r in rows if r[0].id == link_id), None)
    if not row:
        raise HTTPException(404, "Link not found.")
    link = row[0]
    link.history = [*(link.history or []), {"previous": link.status, "status": payload.status,
                                           "notes": payload.notes, "reviewer": user.uid,
                                           "at": datetime.now(timezone.utc).isoformat()}]
    link.status = payload.status
    db.commit()
    return {"status": link.status}

@router.get("/ocr/{evidence_id}/page/{page}")
def ocr_page(evidence_id: str, page: int, db: Session = Depends(get_db),
             user: WorkspaceUser = Depends(get_current_user)):
    require_ocr()
    ev = get_owned_evidence(db, evidence_id, user.uid)
    if ev.file_format != "PDF" or not db.query(OcrWork).filter_by(evidence_id=ev.id).first():
        raise HTTPException(404, "OCR PDF not found.")
    import hashlib
    from pathlib import Path
    from fastapi.responses import Response
    import pymupdf
    path = Path(ev.working_path)
    if path.is_file():
        data = path.read_bytes()
    else:
        from app.services.storage_service import fetch_object_bytes
        data = fetch_object_bytes(ev.cloud_storage_path)
    if not data or hashlib.sha256(data).hexdigest() != ev.sha256_hash:
        raise HTTPException(409, "Working copy integrity check failed.")
    with pymupdf.open(stream=data, filetype="pdf") as doc:
        if page < 1 or page > len(doc):
            raise HTTPException(404, "Page not found.")
        p = doc[page-1]
        p.set_rotation(0)
        if p.rect.get_area() * 1.5**2 > settings.ocr_max_pixels:
            raise HTTPException(413, "Page exceeds preview pixel limit.")
        png = p.get_pixmap(matrix=pymupdf.Matrix(1.5, 1.5), alpha=False).tobytes("png")
    return Response(png, media_type="image/png")

class SourceCorrection(BaseModel):
    observation_id: str = Field(min_length=1, max_length=64)
    reason: str = Field(min_length=1, max_length=1000)
    proposed_value: str = Field(default="", max_length=255)


@router.post("/links/{investigation_id}/{link_id}/source-correction")
def correct_link_source(investigation_id: str, link_id: str, payload: SourceCorrection,
                        db: Session = Depends(get_db), user: WorkspaceUser = Depends(get_current_user)):
    require_links(user)
    inv = get_owned_investigation(db, investigation_id, user.uid)
    rows = visible_links(db, inv, 1, 0, link_id)
    if not rows:
        raise HTTPException(404, "Link not found.")
    link, a, b, _, _ = rows[0]
    if payload.observation_id not in (a.id, b.id):
        raise HTTPException(404, "Source observation not found.")
    obs = a if a.id == payload.observation_id else b
    event = {"reviewer": user.uid, "reason": payload.reason, "proposed_value": payload.proposed_value,
             "at": datetime.now(timezone.utc).isoformat()}
    obs.review_history = [*(obs.review_history or []), event]
    obs.suppressed = True
    obs.active = False
    affected = db.query(HistoricalLink).filter(
        (HistoricalLink.left_observation_id == obs.id) | (HistoricalLink.right_observation_id == obs.id)).all()
    for item in affected:
        item.history = [*(item.history or []), {"status": "STALE", **event}]
        item.status = "STALE"
    db.commit()
    return {"status": "STALE"}
