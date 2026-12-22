"""Exercise Sarvam integrations without spending provider credits."""
import hashlib
from types import SimpleNamespace
from unittest.mock import Mock

import pymupdf
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api import sarvam_tools as routes
from app.api import chat
from app.auth.local_workspace import WorkspaceUser, get_current_user
from app.database import Base, get_db
from app.models.entities import EvidenceFile, EvidenceGap, EvidenceRecord, Investigation
from app.services.sarvam_tools import job_ticket, read_ticket


@pytest.fixture
def setup_tools(monkeypatch, tmp_path):
    monkeypatch.setenv("SARVAM_API_KEY", "test-only-key")
    monkeypatch.setenv("SARVAM_DAILY_REQUEST_LIMIT", "30")
    monkeypatch.setenv("SARVAM_USER_DAILY_REQUEST_LIMIT", "10")
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    sessions = sessionmaker(bind=engine)
    path = tmp_path / "example.pdf"
    with pymupdf.open() as pdf:
        pdf.new_page().insert_text((72, 72), "Example record")
        pdf.save(path)
    raw = path.read_bytes()
    with sessions() as db:
        db.add(Investigation(id="case", owner_uid="owner", title="Example"))
        db.add(EvidenceFile(id="ev", owner_uid="owner", investigation_id="case",
            original_filename="example.pdf", file_format="PDF", mime_type="application/pdf",
            file_size=len(raw), sha256_hash=hashlib.sha256(raw).hexdigest(),
            original_path=str(path), working_path=str(path)))
        db.add(EvidenceRecord(id="record", investigation_id="case", evidence_id="ev",
            source_filename="example.pdf", record_index=1, page_or_row="Page 1", content="invoice payment"))
        db.commit()
    user = WorkspaceUser(uid="owner")
    app = FastAPI()
    app.include_router(routes.router)
    app.include_router(chat.router)
    def db_dep():
        with sessions() as db:
            yield db
    app.dependency_overrides[get_db] = db_dep
    app.dependency_overrides[get_current_user] = lambda: user
    yield TestClient(app), user, path, sessions
    engine.dispose()


def test_text_search_and_limit(setup_tools, monkeypatch):
    http, user, _, _ = setup_tools
    provider = Mock()
    provider.text.translate.return_value = SimpleNamespace(translated_text="translated")
    provider.text_to_speech.convert.return_value = SimpleNamespace(audios=["YXVkaW8="])
    monkeypatch.setattr(routes, "client", lambda: provider)
    monkeypatch.setattr(routes, "embeddings", lambda texts: [[1.0] + [0.0]*767 for _ in texts])
    assert http.post("/api/sarvam/translate", json={"text": "hello", "language": "hi-IN"}).json()["text"] == "translated"
    assert http.post("/api/sarvam/speak", json={"text": "hello", "language": "en-IN"}).json()["audio"]
    result = http.post("/api/sarvam/search", json={"investigation_id": "case", "query": "invoice"})
    assert result.json()["results"][0]["record_id"] == "record"
    monkeypatch.setenv("SARVAM_USER_DAILY_REQUEST_LIMIT", "3")
    assert http.post("/api/sarvam/translate", json={"text": "hello", "language": "hi-IN"}).status_code == 429
    user.uid = "other"
    assert http.post("/api/sarvam/search", json={"investigation_id": "case", "query": "invoice"}).status_code == 404


def test_document_hash_and_job_ticket(setup_tools, monkeypatch):
    http, user, path, _ = setup_tools
    provider = Mock()
    provider.doc_ai.parse.return_value = SimpleNamespace(job_id="job", status="pending")
    provider.doc_ai.get_status.return_value = SimpleNamespace(status="completed")
    provider.doc_ai.get_results.return_value.model_dump.return_value = {"type": "digitise"}
    monkeypatch.setattr(routes, "client", lambda: provider)
    response = http.post("/api/sarvam/document", json={"evidence_id": "ev", "mode": "parse"})
    assert response.status_code == 200
    ticket = response.json()["ticket"]
    assert read_ticket(ticket, "owner") == ("document", "job")
    assert http.post("/api/sarvam/job", json={"ticket": ticket}).json()["result"]["type"] == "digitise"
    user.uid = "other"
    assert http.post("/api/sarvam/job", json={"ticket": ticket}).status_code == 403
    user.uid = "owner"
    assert http.post("/api/sarvam/job", json={"ticket": ticket + "x"}).status_code == 403
    path.write_bytes(b"changed")
    assert http.post("/api/sarvam/document", json={"evidence_id": "ev", "mode": "parse"}).status_code == 409


def test_audio_job_and_expired_or_invalid_ticket(setup_tools, monkeypatch):
    http, _, _, _ = setup_tools
    provider = Mock()
    job = provider.speech_to_text_job.create_job.return_value
    job.job_id = "audio-job"
    monkeypatch.setattr(routes, "client", lambda: provider)
    response = http.post("/api/sarvam/audio", files={"file": ("sample.wav", b"audio", "audio/wav")})
    assert response.status_code == 200
    assert read_ticket(response.json()["ticket"], "owner") == ("audio", "audio-job")
    assert provider.speech_to_text_job.create_job.call_args.kwargs["with_diarization"] is True
    assert http.post("/api/sarvam/audio", files={"file": ("bad.exe", b"bad")}).status_code == 400
    with pytest.raises(ValueError):
        read_ticket("invalid", "owner")
    assert job_ticket("owner", "audio", "job")


def test_chat_and_suggestions_are_scoped_and_counted(setup_tools, monkeypatch):
    http, user, _, sessions = setup_tools
    with sessions() as db:
        db.add(EvidenceGap(id="gap", investigation_id="case", gap_fingerprint="fingerprint",
            gap_category="missing", title="Missing record", description="Record is missing",
            expected_evidence_type="log", detection_method="test", uncertainty_note="Review"))
        db.commit()
    monkeypatch.setattr(chat, "complete", lambda *a, **kw: "Case summary")
    response = http.post("/api/assistant/chat", json={
        "investigation_id": "case", "messages": [{"role": "user", "content": "Summarize"}]})
    assert response.json()["reply"] == "Case summary"
    monkeypatch.setattr(chat, "complete", lambda *a, **kw: '''{"suggestions":[
        {"kind":"gap","title":"Check","explanation":"Missing","next_check":"Review","source_ids":["gap"]},
        {"kind":"clue","title":"Unknown","explanation":"Unknown","next_check":"Review","source_ids":["other"]}
    ]}''')
    result = http.post("/api/assistant/suggestions", json={"investigation_id": "case"}).json()
    assert len(result["suggestions"]) == 1
    assert result["suggestions"][0]["routes"] == ["/gaps"]
    user.uid = "other"
    assert http.get("/api/assistant/brief/case").status_code == 404
