"""Explicit, authenticated requests for Sarvam investigation tools."""
import hashlib
import io
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session
from sarvamai.speech_to_text_job.job import SpeechToTextJob

from app.auth.local_workspace import WorkspaceUser, get_current_user
from app.auth.ownership import get_owned_evidence, get_owned_investigation
from app.database import get_db
from app.models.entities import EvidenceRecord
from app.services.sarvam_service import client
from app.services.sarvam_tools import embeddings, job_ticket, read_ticket, reserve_request
from app.services.storage_service import fetch_object_bytes

router = APIRouter(prefix="/api/sarvam", tags=["Sarvam tools"])
NO_RETRY = {"max_retries": 0}
LANGUAGES = {"en-IN", "hi-IN", "bn-IN", "ta-IN", "te-IN", "kn-IN", "ml-IN",
             "mr-IN", "gu-IN", "pa-IN", "od-IN"}


def unavailable():
    return HTTPException(503, "Sarvam request failed. Check service availability and credits.")


class TextRequest(BaseModel):
    text: str = Field(min_length=1, max_length=2000)
    language: str


@router.post("/translate")
def translate(body: TextRequest, db: Session = Depends(get_db), user: WorkspaceUser = Depends(get_current_user)):
    if body.language not in LANGUAGES:
        raise HTTPException(400, "Unsupported language.")
    reserve_request(db, user)
    try:
        result = client().text.translate(input=body.text, source_language_code="auto",
            target_language_code=body.language, model="mayura:v1", request_options=NO_RETRY)
        return {"text": result.translated_text}
    except Exception:
        raise unavailable() from None


@router.post("/speak")
def speak(body: TextRequest, db: Session = Depends(get_db), user: WorkspaceUser = Depends(get_current_user)):
    if body.language not in LANGUAGES:
        raise HTTPException(400, "Unsupported language.")
    reserve_request(db, user)
    try:
        result = client().text_to_speech.convert(text=body.text, language_code=body.language,
            speaker="shubh", model="bulbul:v3", output_audio_codec="wav", request_options=NO_RETRY)
        return {"audio": result.audios[0]}
    except Exception:
        raise unavailable() from None


class SearchRequest(BaseModel):
    investigation_id: str = Field(min_length=1, max_length=64)
    query: str = Field(min_length=2, max_length=300)


@router.post("/search")
def search(body: SearchRequest, db: Session = Depends(get_db),
           user: WorkspaceUser = Depends(get_current_user)):
    get_owned_investigation(db, body.investigation_id, user.uid)
    records = (db.query(EvidenceRecord).filter_by(investigation_id=body.investigation_id)
               .order_by(EvidenceRecord.record_index.desc(), EvidenceRecord.id).limit(500).all())
    if not records:
        return {"results": [], "considered": 0, "sent": 0}
    terms = set(re.findall(r"\w+", body.query.casefold()))
    records.sort(key=lambda r: len(terms & set(re.findall(r"\w+", (r.content or "").casefold()))), reverse=True)
    shortlist = records[:40]
    texts = ["task: search result | query: " + body.query] + [
        "title: none | text: " + (r.content or "")[:1200] for r in shortlist]
    reserve_request(db, user)
    try:
        vectors = embeddings(texts)
        ranked = sorted(zip(shortlist, vectors[1:]),
                        key=lambda pair: sum(a*b for a, b in zip(vectors[0], pair[1])), reverse=True)
        return {"considered": len(records), "sent": len(shortlist), "results": [
            {"record_id": r.id, "evidence_id": r.evidence_id, "source": r.source_filename,
             "location": r.page_or_row, "text": (r.content or "")[:1200],
             "score": round(sum(a*b for a, b in zip(vectors[0], v)), 4)}
            for r, v in ranked[:10]]}
    except Exception:
        raise unavailable() from None


class DocumentRequest(BaseModel):
    evidence_id: str = Field(min_length=1, max_length=64)
    mode: str = Field(pattern="^(parse|extract)$")


@router.post("/document")
def document(body: DocumentRequest, db: Session = Depends(get_db),
             user: WorkspaceUser = Depends(get_current_user)):
    evidence = get_owned_evidence(db, body.evidence_id, user.uid)
    if evidence.file_format != "PDF" or evidence.file_size > 10 * 1024**2:
        raise HTTPException(400, "Choose a PDF up to 10 MB.")
    try:
        if evidence.cloud_storage_path:
            raw = fetch_object_bytes(evidence.cloud_storage_path)
        else:
            with Path(evidence.original_path).open("rb") as f:
                raw = f.read(10 * 1024**2 + 1)
        if not raw or len(raw) > 10 * 1024**2 or hashlib.sha256(raw).hexdigest() != evidence.sha256_hash:
            raise HTTPException(409, "Original file is unavailable or its hash does not match.")
        import pymupdf
        try:
            with pymupdf.open(stream=io.BytesIO(raw), filetype="pdf") as pdf:
                if not 1 <= len(pdf) <= 5:
                    raise HTTPException(400, "Sarvam processing is limited to PDFs of 1 to 5 pages.")
        except HTTPException:
            raise
        except Exception:
            raise HTTPException(400, "Invalid or unreadable PDF.") from None
        reserve_request(db, user)
        api = client().doc_ai
        files = [(evidence.original_filename, raw)]
        if body.mode == "parse":
            job = api.parse(file=files, output_format="json", request_options=NO_RETRY)
        else:
            schema = {"type": "object", "properties": {
                "document_title": {"type": "string"}, "dates": {"type": "array", "items": {"type": "string"}},
                "references": {"type": "array", "items": {"type": "string"}}}}
            job = api.extract(file=files, schema=json.dumps(schema), output_format="json", request_options=NO_RETRY)
        return {"ticket": job_ticket(user.uid, "document", job.job_id), "status": job.status}
    except HTTPException:
        raise
    except Exception:
        raise unavailable() from None


@router.post("/audio")
def audio(file: UploadFile = File(...), db: Session = Depends(get_db), user: WorkspaceUser = Depends(get_current_user)):
    suffix = Path(file.filename or "").suffix.lower()
    if suffix not in {".wav", ".mp3", ".m4a", ".ogg", ".flac", ".webm", ".aac"}:
        raise HTTPException(400, "Unsupported audio format.")
    raw = file.file.read(20 * 1024**2 + 1)
    if not raw or len(raw) > 20 * 1024**2:
        raise HTTPException(413, "Audio must be nonempty and at most 20 MB.")
    reserve_request(db, user)
    try:
        with TemporaryDirectory() as folder:
            path = Path(folder) / ("recording" + suffix)
            path.write_bytes(raw)
            job = client().speech_to_text_job.create_job(model="saaras:v4", mode="transcribe",
                with_diarization=True, with_timestamps=True, request_options=NO_RETRY)
            job.upload_files(file_paths=[str(path)])
            job.start()
            return {"ticket": job_ticket(user.uid, "audio", job.job_id), "status": "started"}
    except Exception:
        raise unavailable() from None


class TicketRequest(BaseModel):
    ticket: str = Field(min_length=1, max_length=1024)


@router.post("/job")
def job_status(body: TicketRequest, user: WorkspaceUser = Depends(get_current_user)):
    try:
        kind, job_id = read_ticket(body.ticket, user.uid)
    except ValueError:
        raise HTTPException(403, "Invalid or expired job ticket.") from None
    try:
        api = client()
        if kind == "document":
            status = api.doc_ai.get_status(job_id, request_options=NO_RETRY)
            state = str(status.status)
            result = None
            if state == "completed":
                result = api.doc_ai.get_results(job_id, format="json", request_options=NO_RETRY).model_dump(mode="json")
        else:
            job = SpeechToTextJob(job_id=job_id, client=api.speech_to_text_job)
            status = job.get_status()
            state = str(status.job_state).lower()
            result = None
            if state == "completed":
                with TemporaryDirectory() as folder:
                    job.download_outputs(output_dir=folder)
                    result = [json.loads(p.read_text(encoding="utf-8")) for p in Path(folder).glob("*.json")]
        return {"status": state, "result": result}
    except Exception:
        raise unavailable() from None
