"""Local face search. Candidates are leads for human review, never identifications."""

import csv
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from threading import Lock

import cv2
import numpy as np

_ROOT = Path(__file__).resolve().parents[2]
_MODELS = _ROOT / "face_models"
_PHOTOS = _ROOT / "police_photos"
_LOG = _ROOT / "face_search_log.csv"
_LOG_LOCK = Lock()


def _load_models():
    detector = _MODELS / "face_detection_yunet_2023mar.onnx"
    recognizer = _MODELS / "face_recognition_sface_2021dec.onnx"
    missing = [str(p) for p in (detector, recognizer) if not p.is_file()]
    if missing:
        raise ValueError("Missing face model files: " + ", ".join(missing))
    try:
        # Each call owns its networks because setInputSize mutates detector state.
        return (
            cv2.FaceDetectorYN.create(str(detector), "", (320, 320)),
            cv2.FaceRecognizerSF.create(str(recognizer), ""),
        )
    except cv2.error as exc:
        raise ValueError(f"Cannot load YuNet or SFace ONNX files in {_MODELS}") from exc


def _decode(data):
    if not isinstance(data, bytes) or not data:
        raise ValueError("Expected non-empty image bytes.")
    try:
        image = cv2.imdecode(np.frombuffer(data, dtype=np.uint8), cv2.IMREAD_COLOR)
    except cv2.error as exc:
        raise ValueError("Cannot decode image. Check format and file integrity.") from exc
    if image is None:
        raise ValueError("Cannot decode image. Check format and file integrity.")
    # Bound YuNet working memory for high-resolution phone photos.
    height, width = image.shape[:2]
    if max(height, width) > 1920:
        scale = 1920 / max(height, width)
        image = cv2.resize(image, (max(1, round(width * scale)), max(1, round(height * scale))),
                           interpolation=cv2.INTER_AREA)
    return image


def _detect(detector, image):
    height, width = image.shape[:2]
    detector.setInputSize((width, height))
    _, faces = detector.detect(image)
    return () if faces is None else faces


def _feature(recognizer, image, face):
    aligned = recognizer.alignCrop(image, face)
    vector = recognizer.feature(aligned).flatten()
    length = np.linalg.norm(vector)
    if not np.isfinite(length) or length == 0:
        raise ValueError("Cannot extract a usable face feature from this image.")
    return vector / length


def _audit(data, officer, candidates):
    row = [
        datetime.now(timezone.utc).isoformat(),
        officer,
        hashlib.sha256(data).hexdigest(),
        json.dumps(candidates, ensure_ascii=False),
    ]
    with _LOG_LOCK, _LOG.open("a", newline="", encoding="utf-8") as stream:
        writer = csv.writer(stream)
        if stream.tell() == 0:
            writer.writerow(["time", "officer", "photo_sha256", "candidates"])
        writer.writerow(row)


def search_face(data: bytes, officer: str) -> dict:
    """Rank possible matches for human review across all faces in the upload.

    photos_searched counts all attempted reference photos, including skips.
    Each person's score is the maximum cosine over all query/reference pairs.
    """
    candidates = []
    try:
        if not _PHOTOS.is_dir():
            raise ValueError(f"Missing reference photo directory: {_PHOTOS}")
        photos = {
            p.name: p.read_bytes for p in _PHOTOS.iterdir()
            if p.is_file() and p.suffix.lower() in {".jpg", ".jpeg", ".png"}
        }
        result = compare_faces(data, photos)
        candidates = result["candidates"]
        return result
    finally:
        if isinstance(data, bytes):
            _audit(data, officer, candidates)


def compare_faces(data: bytes, photos: dict) -> dict:
    """Compare against request-specific filename to byte-reader mappings."""
    image = _decode(data)
    detector, recognizer = _load_models()
    faces = _detect(detector, image)
    if not len(faces):
        raise ValueError("No face detected in the uploaded photo.")
    queries = np.stack([_feature(recognizer, image, face) for face in faces])

    skipped = []
    best = {}
    for name in sorted(photos):
        try:
            reference = _decode(photos[name]())
            detected = _detect(detector, reference)
            if len(detected) != 1:
                skipped.append(name)
                continue
            feature = _feature(recognizer, reference, detected[0])
        except (OSError, ValueError, cv2.error):
            skipped.append(name)
            continue

        score = float(np.clip((queries @ feature).max(), -1, 1))
        person = Path(name).stem.split("_", 1)[0].upper()
        if score >= 0.363 and (person not in best or score > best[person]["similarity"]):
            best[person] = {
                "person_id": person, "similarity": score, "photo": name
            }

    candidates = sorted(
        best.values(), key=lambda item: (-item["similarity"], item["person_id"])
    )[:5]
    return {
        "faces_in_photo": len(faces),
        "photos_searched": len(photos),
        "photos_skipped": skipped,
        "candidates": candidates,
    }
