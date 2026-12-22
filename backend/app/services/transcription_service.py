"""Private media storage, validation, and replaceable speech recognition engines."""

from __future__ import annotations

import hashlib
import json
import logging
import math
import re
import shutil
import subprocess
import tempfile
import threading
import wave
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Protocol

from app.config import IS_VERCEL, settings
from app.models.entities import TranscriptionJob
from app.services.storage_service import (
    assert_owned_object, delete_object_pair, fetch_object_bytes, sanitize_owner_segment, store_object_bytes,
)
from app.utils.security import resolve_safe_path

logger = logging.getLogger(__name__)
EXTENSIONS = {
    ".mp3": "audio", ".wav": "audio", ".m4a": "audio", ".aac": "audio",
    ".flac": "audio", ".ogg": "audio", ".webm": "audio",
    ".mp4": "video", ".mkv": "video", ".mov": "video", ".avi": "video",
}
MIME = {
    ".mp3": "audio/mpeg", ".wav": "audio/wav", ".m4a": "audio/mp4", ".aac": "audio/aac",
    ".flac": "audio/flac", ".ogg": "audio/ogg", ".webm": "video/webm",
    ".mp4": "video/mp4", ".mkv": "video/x-matroska", ".mov": "video/quicktime", ".avi": "video/x-msvideo",
}
FORMATS = {
    ".mp3": {"mp3"}, ".wav": {"wav"}, ".m4a": {"mov", "mp4", "m4a"},
    ".aac": {"aac"}, ".flac": {"flac"}, ".ogg": {"ogg"},
    ".webm": {"matroska", "webm"}, ".mkv": {"matroska", "webm"},
    ".mp4": {"mov", "mp4"}, ".mov": {"mov", "mp4"}, ".avi": {"avi"},
}
DEMUXERS = "mp3,wav,mov,mp4,m4a,aac,flac,ogg,matroska,webm,avi"


class MediaError(ValueError):
    """A safe, user-facing processing error."""


class MediaLimitError(MediaError):
    pass


def signature_matches(ext: str, data: bytes) -> bool:
    if ext == ".mp3":
        return data.startswith(b"ID3") or (len(data) >= 2 and data[0] == 0xff and data[1] & 0xe0 == 0xe0 and data[1] & 0x06 != 0)
    if ext == ".aac":
        return len(data) >= 2 and data[0] == 0xff and data[1] & 0xf6 == 0xf0
    if ext == ".wav":
        return data[:4] in (b"RIFF", b"RF64") and data[8:12] == b"WAVE"
    if ext == ".avi":
        return data[:4] == b"RIFF" and data[8:12] == b"AVI "
    if ext in {".m4a", ".mp4", ".mov"}:
        return len(data) >= 12 and data[4:8] in (b"ftyp", b"moov", b"mdat", b"wide")
    if ext in {".webm", ".mkv"}:
        return data.startswith(b"\x1aE\xdf\xa3") and (b"webm" if ext == ".webm" else b"matroska") in data[:4096]
    return data.startswith({".flac": b"fLaC", ".ogg": b"OggS", ".webm": b"\x1aE\xdf\xa3", ".mkv": b"\x1aE\xdf\xa3"}.get(ext, b"\x00invalid"))


def _local_path(job_id: str, ext: str) -> Path:
    if not re.fullmatch(r"[0-9a-f]{32}", job_id) or ext not in EXTENSIONS:
        raise MediaError("Invalid media reference.")
    return resolve_safe_path(settings.working_dir / "transcriptions", job_id + ext)


def store_media(job_id: str, inv: str, uid: str, ext: str, data: bytes) -> str | None:
    key = f"transcriptions/{sanitize_owner_segment(uid)}/{inv}/{job_id}{ext}"
    if settings.active_object_storage_backend == "vercel_blob":
        raise MediaError("Transcription requires private Supabase storage or a persistent local volume.")
    if settings.active_object_storage_backend != "local":
        _, ref = store_object_bytes(key, data, MIME[ext])
        return ref
    if IS_VERCEL:
        raise MediaError("Private object storage is required for transcription on this deployment.")
    path = _local_path(job_id, ext)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with path.open("xb") as out:
        out.write(data)
    return None


def read_media(job: TranscriptionJob) -> bytes:
    if job.storage_ref:
        assert_owned_object(job.storage_ref, job.owner_uid, job.investigation_id, "transcriptions")
        data = fetch_object_bytes(job.storage_ref)
    else:
        path = _local_path(job.id, job.extension)
        data = path.read_bytes() if path.is_file() else None
    if data is None or hashlib.sha256(data).hexdigest() != job.sha256:
        raise MediaError("Media is unavailable or its integrity check failed.")
    return data


def remove_media(job: TranscriptionJob) -> None:
    if job.storage_ref:
        assert_owned_object(job.storage_ref, job.owner_uid, job.investigation_id, "transcriptions")
        delete_object_pair(job.storage_ref)
    else:
        _local_path(job.id, job.extension).unlink(missing_ok=True)
    if getattr(job, "preview_ref", None):
        assert_owned_object(job.preview_ref, job.owner_uid, job.investigation_id, "transcriptions")
        delete_object_pair(job.preview_ref)
    if getattr(job, "has_preview", False):
        _preview_path(job.id).unlink(missing_ok=True)


def _preview_path(job_id: str) -> Path:
    path = _local_path(job_id, ".mp4")
    return path.with_name(job_id + "-preview.mp4")


def store_preview(job, path: Path):
    if path.stat().st_size > 200 * 1024**2:
        raise MediaError("Video preview exceeds the 200 MB preview limit.")
    if job.storage_ref:
        key = f"transcriptions/{sanitize_owner_segment(job.owner_uid)}/{job.investigation_id}/{job.id}-preview.mp4"
        _, ref = store_object_bytes(key, path.read_bytes(), "video/mp4")
        return ref
    target = _preview_path(job.id)
    target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    shutil.copyfile(path, target)
    return None


def check_preview_capacity(db, job, size):
    from sqlalchemy import func
    from app.models.entities import ArchiveStagingSession, EvidenceFile, GuestWorkspace
    from app.services.quota_service import acquire_guard
    acquire_guard(db, "storage")
    if not db.get(GuestWorkspace, job.owner_uid):
        return
    guest_ids = db.query(GuestWorkspace.uid)
    def totals(owner_filter):
        evidence = db.query(func.coalesce(func.sum(EvidenceFile.file_size), 0)).filter(owner_filter(EvidenceFile.owner_uid)).scalar()
        media = db.query(func.coalesce(func.sum(TranscriptionJob.size_bytes + TranscriptionJob.preview_size), 0)).filter(
            owner_filter(TranscriptionJob.owner_uid)).scalar()
        staged = db.query(func.coalesce(func.sum(ArchiveStagingSession.expected_size), 0)).filter(
            owner_filter(ArchiveStagingSession.owner_uid), ArchiveStagingSession.cleaned_at.is_(None)).scalar()
        return evidence + media + staged
    if totals(lambda col: col == job.owner_uid) + size > settings.guest_max_total_storage_mb * 1024**2:
        raise MediaError("Video preview exceeds workspace storage capacity.")
    if totals(lambda col: col.in_(guest_ids)) + size > settings.global_guest_storage_mb * 1024**2:
        raise MediaError("Video preview exceeds global storage capacity.")


def read_preview(job):
    if not job.has_preview:
        raise MediaError("Preview is unavailable.")
    if job.preview_ref:
        assert_owned_object(job.preview_ref, job.owner_uid, job.investigation_id, "transcriptions")
        data = fetch_object_bytes(job.preview_ref)
    else:
        data = _preview_path(job.id).read_bytes()
    if not data:
        raise MediaError("Preview is unavailable.")
    return data


def _run(command: list[str], timeout: int) -> bytes:
    try:
        result = subprocess.run(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, timeout=timeout, check=True)
        return result.stdout
    except FileNotFoundError:
        raise MediaError("FFmpeg and FFprobe must be installed on the worker.") from None
    except (subprocess.SubprocessError, OSError):
        raise MediaError("Media could not be decoded or exceeded the processing time limit.") from None


def prepare_audio(source: Path, target: Path, ext: str) -> tuple[float, bool]:
    raw = _run(["ffprobe", "-v", "error", "-protocol_whitelist", "file,pipe",
                "-format_whitelist", DEMUXERS, "-show_format", "-show_streams", "-of", "json", str(source)], 60)
    try:
        info = json.loads(raw)
        formats = set(info["format"]["format_name"].split(","))
        streams = info["streams"]
        raw_duration = info["format"].get("duration")
        duration = float(raw_duration) if raw_duration not in (None, "N/A") else None
    except (ValueError, KeyError, TypeError):
        raise MediaError("Media format or duration could not be determined.") from None
    if not formats.intersection(FORMATS[ext]):
        raise MediaError("The file contents do not match the selected format.")
    if duration is not None and (not math.isfinite(duration) or duration <= 0 or duration > settings.transcription_max_seconds):
        raise MediaError("Media exceeds the configured duration limit or has an invalid duration.")
    if not any(s.get("codec_type") == "audio" for s in streams):
        raise MediaError("This video has no audio track to transcribe.")
    if EXTENSIONS[ext] == "video" and not any(s.get("codec_type") == "video" for s in streams):
        raise MediaError("The file does not contain a video track.")
    _run(["ffmpeg", "-y", "-nostdin", "-v", "error", "-protocol_whitelist", "file,pipe",
          "-format_whitelist", DEMUXERS, "-i", str(source), "-map", "0:a:0", "-vn",
          "-ac", "1", "-ar", "16000", "-t", str(settings.transcription_max_seconds + 1),
          "-f", "wav", str(target)], min(1800, settings.transcription_max_seconds + 60))
    try:
        with wave.open(str(target)) as wav:
            decoded = wav.getnframes() / wav.getframerate()
    except (wave.Error, OSError):
        raise MediaError("Audio extraction failed.") from None
    if decoded <= 0 or decoded > settings.transcription_max_seconds:
        raise MediaError("Extracted audio exceeds the configured duration limit.")
    return duration or decoded, any(s.get("codec_type") == "video" and not s.get("disposition", {}).get("attached_pic") for s in streams)


def prepare_preview(source: Path, target: Path):
    _run(["ffmpeg", "-y", "-nostdin", "-v", "error", "-protocol_whitelist", "file,pipe",
          "-format_whitelist", DEMUXERS, "-i", str(source), "-map", "0:v:0", "-map", "0:a:0",
          "-vf", "scale=854:480:force_original_aspect_ratio=decrease:force_divisible_by=2", "-c:v", "libx264",
          "-preset", "veryfast", "-crf", "28", "-pix_fmt", "yuv420p", "-t", str(settings.transcription_max_seconds + 1), "-c:a", "aac",
          "-b:a", "96k", "-fs", str(200 * 1024**2 + 1), "-movflags", "+faststart", str(target)],
         settings.transcription_max_seconds + 600)
    if target.stat().st_size >= 200 * 1024**2:
        raise MediaError("Video preview exceeds the 200 MB preview limit.")
    raw = _run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "json", str(target)], 60)
    try:
        duration = float(json.loads(raw)["format"]["duration"])
    except (KeyError, ValueError, TypeError):
        raise MediaError("Video preview duration could not be determined.") from None
    if duration > settings.transcription_max_seconds + 0.1:
        raise MediaLimitError("Video exceeds the configured duration limit.")


class SpeechEngine(Protocol):
    def transcribe(self, audio: Path, language: str | None, words: bool, diarize: bool) -> tuple[str, list[dict]]: ...


def assign_speakers(segments: list[dict], turns):
    """Assign the speaker with the largest time overlap to each segment."""
    tracks = [(turn.start, turn.end, speaker) for turn, _, speaker in turns.itertracks(yield_label=True)]
    for seg in segments:
        overlaps = {}
        for start, end, speaker in tracks:
            overlap = max(0, min(seg["end"], end) - max(seg["start"], start))
            overlaps[speaker] = overlaps.get(speaker, 0) + overlap
        if overlaps and max(overlaps.values()) > 0:
            seg["speaker"] = max(overlaps, key=overlaps.get)


class FasterWhisperEngine:
    _model = None
    _lock = threading.Lock()

    @classmethod
    def model(cls):
        with cls._lock:
            if cls._model is None:
                try:
                    from faster_whisper import WhisperModel
                except ImportError:
                    raise MediaError("The Faster-Whisper worker dependency is not installed.") from None
                cls._model = WhisperModel(settings.transcription_model, device=settings.transcription_device,
                                          compute_type=settings.transcription_compute_type)
        return cls._model

    def transcribe(self, audio: Path, language: str | None, words: bool, diarize: bool) -> tuple[str, list[dict]]:
        segments, info = self.model().transcribe(str(audio), language=language, task="transcribe",
                                                 word_timestamps=words, vad_filter=True, multilingual=True,
                                                 vad_parameters={"threshold": 0.35, "speech_pad_ms": 400},
                                                 language_detection_segments=3)
        result = []
        for seg in segments:
            result.append({"start": round(float(seg.start), 3), "end": round(float(seg.end), 3), "text": seg.text.strip(),
                           "speaker": None, "words": [{"start": round(float(w.start), 3), "end": round(float(w.end), 3),
                                                       "text": w.word} for w in (seg.words or [])]})
        if diarize:
            if not settings.transcription_diarization_token:
                raise MediaError("Speaker identification is not configured on this worker.")
            try:
                from pyannote.audio import Pipeline
            except ImportError:
                raise MediaError("The optional speaker identification dependency is not installed.") from None
            pipeline = Pipeline.from_pretrained("pyannote/speaker-diarization-community-1",
                                                 token=settings.transcription_diarization_token)
            if pipeline is None:
                raise MediaError("Speaker identification model access is unavailable.")
            import soundfile as sf
            import torch
            waveform, sample_rate = sf.read(str(audio), dtype="float32", always_2d=True)
            turns = pipeline({"waveform": torch.from_numpy(waveform.T.copy()), "sample_rate": sample_rate}).speaker_diarization
            assign_speakers(result, turns)
        return info.language, result


def utcnow():
    return datetime.now(timezone.utc)


@contextmanager
def _heartbeat(factory, job_id):
    stopped = threading.Event()

    def pulse():
        while not stopped.wait(30):
            try:
                with factory.begin() as db:
                    db.query(TranscriptionJob).filter_by(id=job_id, status="RUNNING").update({"heartbeat_at": utcnow()})
            except Exception:
                logger.exception("Transcription heartbeat failed")

    thread = threading.Thread(target=pulse, daemon=True, name="transcription-heartbeat")
    thread.start()
    try:
        yield
    finally:
        stopped.set()
        thread.join(timeout=5)


def process_one(factory, engine: SpeechEngine | None = None) -> bool:
    """Claim one job atomically. A crashed worker's old job is marked failed."""
    with factory() as db:
        cutoff = utcnow() - timedelta(minutes=5)
        db.query(TranscriptionJob).filter(TranscriptionJob.status == "RUNNING", TranscriptionJob.heartbeat_at < cutoff).update(
            {"status": "FAILED", "error": "Worker stopped before completing the job.", "completed_at": utcnow()},
            synchronize_session=False)
        db.commit()
        job = db.query(TranscriptionJob).filter_by(status="QUEUED").order_by(TranscriptionJob.created_at).first()
        if not job:
            return False
        jid = job.id
        changed = db.query(TranscriptionJob).filter_by(id=jid, status="QUEUED").update(
            {"status": "RUNNING", "progress": 10, "started_at": utcnow(), "heartbeat_at": utcnow()}, synchronize_session=False)
        db.commit()
        if not changed:
            return False
        db.refresh(job)
        ext, language, words, diarize = job.extension, job.requested_language, job.word_timestamps, job.diarize
        try:
            data = read_media(job)
        except Exception:
            logger.exception("Unable to read transcription media %s", jid)
            data = None
    try:
        if data is None:
            raise MediaError("Media is unavailable or its integrity check failed.")
        with _heartbeat(factory, jid), tempfile.TemporaryDirectory(prefix="tracemind-transcription-") as directory:
            source, audio = Path(directory) / ("input" + ext), Path(directory) / "audio.wav"
            source.write_bytes(data)
            duration, has_video = prepare_audio(source, audio, ext)
            with factory.begin() as db:
                db.query(TranscriptionJob).filter_by(id=jid, status="RUNNING").update({"progress": 30})
            detected, segments = (engine or FasterWhisperEngine()).transcribe(audio, language, words, diarize)
            if has_video:
                with factory.begin() as db:
                    db.query(TranscriptionJob).filter_by(id=jid, status="RUNNING").update({"progress": 70})
                preview = Path(directory) / "preview.mp4"
                try:
                    prepare_preview(source, preview)
                    with factory.begin() as db:
                        current = db.get(TranscriptionJob, jid)
                        if current:
                            size = preview.stat().st_size
                            check_preview_capacity(db, current, size)
                            current.preview_ref = store_preview(current, preview)
                            current.has_preview = True
                            current.preview_size = size
                            current.media_type = "video"
                except MediaLimitError:
                    raise
                except Exception as exc:
                    logger.warning("Browser video preview unavailable for %s", jid)
                    with factory.begin() as db:
                        db.query(TranscriptionJob).filter_by(id=jid).update({
                            "preview_error": str(exc)[:255] if isinstance(exc, MediaError)
                            else "Browser video preview could not be generated."
                        })
        with factory.begin() as db:
            db.query(TranscriptionJob).filter_by(id=jid, status="RUNNING").update(
                {"status": "COMPLETED", "progress": 100, "duration": duration, "language": detected,
                 "segments": segments, "completed_at": utcnow(),
                 **({"media_type": "video"} if has_video else {})})
    except Exception as exc:
        if not isinstance(exc, MediaError):
            logger.exception("Transcription job %s failed", jid)
        message = str(exc) if isinstance(exc, MediaError) else "Transcription failed. Check worker configuration and retry."
        with factory.begin() as db:
            db.query(TranscriptionJob).filter_by(id=jid, status="RUNNING").update(
                {"status": "FAILED", "error": message[:255], "completed_at": utcnow()})
    return True
