"""Authenticated, investigation-scoped transcription workspace."""
import hashlib
import io
import json
from pathlib import PurePosixPath
from uuid import uuid4
from xml.sax.saxutils import escape

from fastapi import APIRouter, Depends, File, Form, HTTPException, Response, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.auth.local_workspace import WorkspaceUser, get_current_user
from app.auth.ownership import get_owned_investigation
from app.config import settings
from app.database import get_db
from app.models.entities import TranscriptionJob
from app.services.quota_service import enforce_upload_quota, check_guest_feature_enabled, get_effective_limits
from app.services.transcription_service import (
    EXTENSIONS, MIME, MediaError, read_media, read_preview, remove_media, signature_matches, store_media,
)

router = APIRouter(prefix="/api/transcriptions", tags=["Transcriptions"])


@router.get("/capabilities")
def capabilities(user: WorkspaceUser = Depends(get_current_user)):
    return {"max_mb": min(settings.transcription_max_mb, get_effective_limits(user.account_type)["max_file_size_mb"]),
            "max_seconds": settings.transcription_max_seconds,
            "speaker_identification": bool(settings.transcription_diarization_token)}


def owned_job(db, job_id, user):
    job = db.query(TranscriptionJob).filter_by(id=job_id, owner_uid=user.uid).first()
    if not job:
        raise HTTPException(404, "Transcription not found.")
    get_owned_investigation(db, job.investigation_id, user.uid)
    return job


def serialize(job):
    return {key: getattr(job, key) for key in (
        "id", "investigation_id", "filename", "media_type", "size_bytes", "status", "progress",
        "language", "duration", "segments", "error", "preview_error", "created_at", "word_timestamps", "diarize",
    )}


@router.get("")
def list_jobs(investigation_id: str, db: Session = Depends(get_db), user: WorkspaceUser = Depends(get_current_user)):
    get_owned_investigation(db, investigation_id, user.uid)
    return [serialize(j) for j in db.query(TranscriptionJob).filter_by(
        investigation_id=investigation_id, owner_uid=user.uid).order_by(TranscriptionJob.created_at.desc()).all()]


@router.post("", status_code=202)
def upload(investigation_id: str = Form(...), file: UploadFile = File(...),
           language: str = Form("auto"), word_timestamps: bool = Form(False), diarize: bool = Form(False),
           db: Session = Depends(get_db), user: WorkspaceUser = Depends(get_current_user)):
    get_owned_investigation(db, investigation_id, user.uid)
    check_guest_feature_enabled(user, "ml")
    if language not in {"auto", "en", "hi"}:
        raise HTTPException(400, "Choose automatic detection, English, or Hindi.")
    if diarize and not settings.transcription_diarization_token:
        raise HTTPException(400, "Speaker identification is not configured.")
    filename = (file.filename or "").replace("\\", "/").split("/")[-1]
    ext = PurePosixPath(filename).suffix.lower()
    if not filename or len(filename) > 180 or ext not in EXTENSIONS:
        raise HTTPException(400, "Unsupported media filename or format.")
    limit = min(settings.transcription_max_mb * 1024**2, get_effective_limits(user.account_type)["max_file_size_bytes"])
    data = file.file.read(limit + 1)
    if len(data) > limit:
        raise HTTPException(413, "Media exceeds the configured size limit.")
    if not signature_matches(ext, data):
        raise HTTPException(400, "Media contents do not match the selected format.")
    enforce_upload_quota(db, user, investigation_id, 1, len(data))
    job_id = uuid4().hex
    try:
        ref = store_media(job_id, investigation_id, user.uid, ext, data)
    except MediaError as exc:
        raise HTTPException(503, str(exc)) from None
    except Exception:
        raise HTTPException(503, "Media storage is unavailable.") from None
    job = TranscriptionJob(id=job_id, investigation_id=investigation_id, owner_uid=user.uid,
                           filename=filename, extension=ext, media_type=EXTENSIONS[ext],
                           size_bytes=len(data), sha256=hashlib.sha256(data).hexdigest(), storage_ref=ref,
                           requested_language=None if language == "auto" else language,
                           word_timestamps=word_timestamps, diarize=diarize)
    db.add(job)
    try:
        db.commit()
    except Exception:
        db.rollback()
        remove_media(job)
        raise
    db.refresh(job)
    return serialize(job)


@router.get("/{job_id}")
def status(job_id: str, db: Session = Depends(get_db), user: WorkspaceUser = Depends(get_current_user)):
    return serialize(owned_job(db, job_id, user))


@router.get("/{job_id}/media")
def media(job_id: str, original: bool = False, db: Session = Depends(get_db), user: WorkspaceUser = Depends(get_current_user)):
    job = owned_job(db, job_id, user)
    try:
        data = read_preview(job) if job.has_preview and not original else read_media(job)
    except Exception:
        raise HTTPException(404, "Media is unavailable.") from None
    return Response(data, media_type="video/mp4" if job.has_preview and not original else MIME[job.extension],
                    headers={"Cache-Control": "no-store"})


class SegmentEdit(BaseModel):
    text: str = Field(max_length=10000)
    speaker: str | None = Field(default=None, max_length=80)


class TranscriptEdit(BaseModel):
    segments: list[SegmentEdit] = Field(max_length=100000)


@router.patch("/{job_id}")
def edit(job_id: str, body: TranscriptEdit, db: Session = Depends(get_db), user: WorkspaceUser = Depends(get_current_user)):
    job = owned_job(db, job_id, user)
    if job.status != "COMPLETED" or len(body.segments) != len(job.segments):
        raise HTTPException(409, "Only completed transcripts with unchanged segment count can be edited.")
    job.segments = [{**old, "text": new.text, "speaker": new.speaker,
                     # Word alignment no longer applies after text changes.
                     "words": old.get("words", []) if old["text"] == new.text else []}
                    for old, new in zip(job.segments, body.segments)]
    db.commit()
    return serialize(job)


def stamp(seconds, separator):
    ms = max(0, round(float(seconds) * 1000))
    hours, ms = divmod(ms, 3600000)
    minutes, ms = divmod(ms, 60000)
    seconds, ms = divmod(ms, 1000)
    return f"{hours:02}:{minutes:02}:{seconds:02}{separator}{ms:03}"


def export_bytes(job, fmt):
    segments = job.segments or []
    lines = [(f"{s['speaker']}: " if s.get("speaker") else "") + s["text"] for s in segments]
    if fmt == "json":
        return json.dumps({"filename": job.filename, "language": job.language, "segments": segments},
                          ensure_ascii=False, indent=2).encode()
    if fmt == "txt":
        return "\n".join(lines).encode()
    if fmt in {"srt", "vtt"}:
        sep = "," if fmt == "srt" else "."
        cues = [f"{i}\n{stamp(s['start'], sep)} --> {stamp(s['end'], sep)}\n{escape(line)}"
                for i, (s, line) in enumerate(zip(segments, lines), 1)]
        return (("WEBVTT\n\n" if fmt == "vtt" else "") + "\n\n".join(cues) + "\n").encode()
    if fmt == "docx":
        from docx import Document
        doc = Document()
        doc.add_heading("Transcript", 0)
        for line in lines:
            doc.add_paragraph(line)
        out = io.BytesIO()
        doc.save(out)
        return out.getvalue()
    if fmt == "pdf":
        from reportlab.pdfgen import canvas
        from reportlab.pdfbase import pdfmetrics
        from reportlab.pdfbase.ttfonts import TTFont
        from pathlib import Path
        import os
        paths = [os.environ.get("TRACEMIND_TRANSCRIPTION_PDF_FONT", ""),
                 "/usr/share/fonts/truetype/noto/NotoSansDevanagari-Regular.ttf",
                 "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
                 "C:/Windows/Fonts/Nirmala.ttc"]
        required = {ord(c) for line in lines for c in line if not c.isspace() and c not in "\u200c\u200d"}
        font = None
        for path in paths:
            if not path or not Path(path).is_file():
                continue
            name = "Transcript" + hashlib.sha256(path.encode()).hexdigest()[:12]
            try:
                if name not in pdfmetrics.getRegisteredFontNames():
                    pdfmetrics.registerFont(TTFont(name, path))
                if required.issubset(pdfmetrics.getFont(name).face.charToGlyph):
                    font = name
                    break
            except Exception:
                continue
        if not font:
            raise HTTPException(503, "Configure a Unicode PDF font covering the transcript's characters.")
        out = io.BytesIO()
        pdf = canvas.Canvas(out)
        y = 790
        for line in lines:
            # Wrap by measured width, including long unbroken strings.
            chunk = ""
            for char in line + "\n":
                if char == "\n" or pdfmetrics.stringWidth(chunk + char, font, 11) > 490:
                    if y < 45:
                        pdf.showPage()
                        y = 790
                    pdf.setFont(font, 11)
                    pdf.drawString(40, y, chunk, shaping=True)
                    y -= 16
                    chunk = ""
                if char != "\n":
                    chunk += char
        pdf.save()
        return out.getvalue()
    raise HTTPException(400, "Unsupported export format.")


@router.get("/{job_id}/export/{fmt}")
def export(job_id: str, fmt: str, db: Session = Depends(get_db), user: WorkspaceUser = Depends(get_current_user)):
    job = owned_job(db, job_id, user)
    if job.status != "COMPLETED":
        raise HTTPException(409, "Transcript is not ready.")
    data = export_bytes(job, fmt)
    return Response(data, media_type="application/octet-stream",
                    headers={"Content-Disposition": f'attachment; filename="transcript.{fmt}"'})


@router.delete("/{job_id}", status_code=204)
def delete(job_id: str, db: Session = Depends(get_db), user: WorkspaceUser = Depends(get_current_user)):
    job = owned_job(db, job_id, user)
    changed = db.query(TranscriptionJob).filter(
        TranscriptionJob.id == job_id, TranscriptionJob.status.in_(["QUEUED", "COMPLETED", "FAILED", "DELETING"])
    ).update({"status": "DELETING"}, synchronize_session=False)
    db.commit()
    if not changed:
        raise HTTPException(409, "Wait for the running job to finish before deleting.")
    db.refresh(job)
    try:
        remove_media(job)
    except Exception:
        job.status = "FAILED"
        job.error = "Media cleanup failed. Retry deletion."
        db.commit()
        raise HTTPException(503, "Media cleanup failed. Retry deletion.") from None
    db.delete(job)
    db.commit()
    return Response(status_code=204)
