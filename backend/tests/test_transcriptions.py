import io
import json
import math
import shutil
import struct
import subprocess
import wave
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.api.transcriptions import export_bytes
from app.models.entities import Investigation, TranscriptionJob
from app.services import transcription_service as service


def wav_bytes():
    out = io.BytesIO()
    with wave.open(out, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(16000)
        wav.writeframes(b"".join(struct.pack("<h", int(2000 * math.sin(i / 10))) for i in range(16000)))
    return out.getvalue()


def test_upload_worker_edit_export_and_ownership(test_ctx, monkeypatch):
    client, sessions = test_ctx["client"], test_ctx["SessionLocal"]
    with sessions.begin() as db:
        db.add(Investigation(id="case", owner_uid=test_ctx["investigator_uid"], title="Case"))
    raw = wav_bytes()
    assert client.post("/api/transcriptions", data={"investigation_id": "case"},
                       files={"file": ("bad.wav", b"not audio")}).status_code == 400
    response = client.post("/api/transcriptions", data={"investigation_id": "case", "word_timestamps": "true"},
                           files={"file": ("recording.wav", raw, "audio/wav")})
    assert response.status_code == 202, response.text
    job = response.json()
    jid = job["id"]
    assert job["status"] == "QUEUED"
    assert client.get(f"/api/transcriptions/{jid}/media").content == raw
    other = test_ctx["make_client"](test_ctx["make_token"](sub="22222222-2222-2222-2222-222222222222"))
    assert other.get(f"/api/transcriptions/{jid}").status_code in (403, 404)

    monkeypatch.setattr(service, "prepare_audio", lambda *args: (1.0, False))
    class Engine:
        def transcribe(self, audio, language, words, diarize):
            assert words
            return "hi", [{"start": 0, "end": 1, "text": "नमस्ते", "speaker": None, "words": []}]
    assert service.process_one(sessions, Engine())
    assert not service.process_one(sessions, Engine())
    done = client.get(f"/api/transcriptions/{jid}").json()
    assert done["status"] == "COMPLETED" and done["language"] == "hi"
    edited = client.patch(f"/api/transcriptions/{jid}", json={"segments": [{"text": "नमस्ते दुनिया", "speaker": "A"}]})
    assert edited.status_code == 200
    for fmt in ("txt", "json", "srt", "vtt", "docx"):
        exported = client.get(f"/api/transcriptions/{jid}/export/{fmt}")
        assert exported.status_code == 200 and exported.content
    pdf = client.get(f"/api/transcriptions/{jid}/export/pdf")
    # Systems without a Devanagari font must fail explicitly rather than emit missing glyphs.
    assert pdf.status_code in (200, 503)
    assert json.loads(client.get(f"/api/transcriptions/{jid}/export/json").content)["segments"][0]["speaker"] == "A"
    assert client.delete(f"/api/transcriptions/{jid}").status_code == 204
    assert client.get(f"/api/transcriptions/{jid}").status_code == 404


def test_failed_job_and_invalid_export(test_ctx, monkeypatch):
    sessions, client = test_ctx["SessionLocal"], test_ctx["client"]
    with sessions.begin() as db:
        db.add(Investigation(id="case", owner_uid=test_ctx["investigator_uid"], title="Case"))
    response = client.post("/api/transcriptions", data={"investigation_id": "case"},
                           files={"file": ("test.wav", wav_bytes())})
    jid = response.json()["id"]
    def fail(*args):
        raise service.MediaError("Invalid audio.")
    monkeypatch.setattr(service, "prepare_audio", fail)
    service.process_one(sessions)
    assert client.get(f"/api/transcriptions/{jid}").json()["error"] == "Invalid audio."
    assert client.get(f"/api/transcriptions/{jid}/export/txt").status_code == 409


def test_format_validation_and_timestamps():
    assert service.signature_matches(".wav", wav_bytes())
    assert not service.signature_matches(".mp4", wav_bytes())
    assert not service.signature_matches(".aac", b"ID3hello")
    job = SimpleNamespace(filename="a.wav", language="en", segments=[
        {"start": 1.25, "end": 3.5, "text": "Hello", "speaker": "A"}])
    assert b"00:00:01,250 --> 00:00:03,500" in export_bytes(job, "srt")
    assert export_bytes(job, "vtt").startswith(b"WEBVTT")


def test_speaker_overlap_assignment():
    turns = SimpleNamespace(itertracks=lambda **kwargs: iter([
        (SimpleNamespace(start=0, end=2), None, "A"),
        (SimpleNamespace(start=2, end=5), None, "B"),
    ]))
    segments = [{"start": 1, "end": 4, "speaker": None}, {"start": 6, "end": 7, "speaker": None}]
    service.assign_speakers(segments, turns)
    assert [s["speaker"] for s in segments] == ["B", None]


@pytest.mark.skipif(not shutil.which("ffmpeg") or not shutil.which("ffprobe"), reason="FFmpeg unavailable")
def test_real_video_extraction_and_silent_video(tmp_path):
    audio = tmp_path / "audio.wav"
    audio.write_bytes(wav_bytes())
    video = tmp_path / "video.mp4"
    silent = tmp_path / "silent.mp4"
    base = ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=c=black:s=160x120:r=10:d=1"]
    subprocess.run(base + ["-i", str(audio), "-c:v", "libx264", "-c:a", "aac", "-shortest", str(video)], check=True)
    subprocess.run(base + ["-an", "-c:v", "libx264", str(silent)], check=True)
    duration, has_video = service.prepare_audio(video, tmp_path / "decoded.wav", ".mp4")
    assert duration > 0 and has_video
    service.prepare_preview(video, tmp_path / "preview.mp4")
    assert (tmp_path / "preview.mp4").stat().st_size > 0
    with pytest.raises(service.MediaError, match="no audio"):
        service.prepare_audio(silent, tmp_path / "none.wav", ".mp4")
