"""Optional OCR. Run the durable queue with python -m app.services.image_ocr worker."""
import csv
import hashlib
import io
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
from datetime import datetime, timedelta, timezone
from typing import Protocol

from app.config import settings
from app.models.entities import EvidenceFile, EvidenceRecord, OcrObservation, OcrWork
from app.utils.security import generate_id


def now():
    return datetime.now(timezone.utc)


def validate_image(data: bytes, expected: str):
    # Lazy import keeps the normal application independent of optional OCR packages.
    from PIL import Image
    with Image.open(io.BytesIO(data)) as im:
        if im.format != expected or im.width * im.height > settings.ocr_max_pixels:
            raise ValueError("Image format or dimensions are invalid.")
        im.verify()
    with Image.open(io.BytesIO(data)) as im:
        im.load()
        return im.size


class OcrProvider(Protocol):
    def extract(self, png: bytes) -> tuple[list[dict], dict]: ...


class TesseractProvider:
    def cache_identity(self):
        import re
        exe = shutil.which("tesseract")
        if not exe:
            raise FileNotFoundError("Tesseract executable unavailable.")
        def output(args):
            return subprocess.run([exe, *args], capture_output=True, timeout=settings.ocr_timeout_seconds,
                                  check=True).stdout.decode("utf-8", errors="replace")
        version = output(["--version"]).splitlines()[0]
        listing = output(["--list-langs"]).splitlines()
        languages = settings.ocr_languages.split("+")
        missing = set(languages) - {x.strip() for x in listing[1:]}
        if missing:
            raise FileNotFoundError("Unavailable OCR languages: " + ", ".join(sorted(missing)))
        match = re.search(r'"([^"]+)"', listing[0] if listing else "")
        if not match:
            return None
        hashes = []
        for lang in languages:
            if not lang.replace("_", "").isalnum():
                raise ValueError("Invalid OCR language.")
            path = Path(match.group(1)) / (lang + ".traineddata")
            if not path.is_file():
                return None
            hashes.append(hashlib.sha256(path.read_bytes()).hexdigest())
        return repr((version, hashes))

    def extract(self, png):
        exe = shutil.which("tesseract")
        if not exe:
            raise FileNotFoundError("Tesseract executable unavailable.")
        env = dict(os.environ, OMP_THREAD_LIMIT="1", OMP_NUM_THREADS="1")
        timeout = settings.ocr_timeout_seconds
        languages = settings.ocr_languages.split("+")
        if not languages or any(not x.replace("_", "").isalnum() for x in languages):
            raise ValueError("Invalid OCR languages.")
        def run(args, **kwargs):
            def limits():
                import resource
                resource.setrlimit(resource.RLIMIT_AS, (1024**3, 1024**3))
                resource.setrlimit(resource.RLIMIT_CPU, (timeout + 1, timeout + 1))
            if os.name == "posix":
                kwargs["preexec_fn"] = limits
            return subprocess.run([exe, *args], capture_output=True, timeout=timeout,
                                  check=True, env=env, **kwargs).stdout.decode("utf-8", errors="replace")
        installed = set(run(["--list-langs"]).splitlines()[1:])
        missing = set(languages) - {x.strip() for x in installed}
        if missing:
            raise FileNotFoundError("Unavailable OCR languages: " + ", ".join(sorted(missing)))
        version = run(["--version"]).splitlines()[0]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "working.png"
            path.write_bytes(png)
            tsv = run([str(path), "stdout", "-l", settings.ocr_languages, "tsv"])
        lines = {}
        for row in csv.DictReader(io.StringIO(tsv), delimiter="\t"):
            if row.get("level") != "5" or not row.get("text", "").strip():
                continue
            key = tuple(row[k] for k in ("block_num", "par_num", "line_num"))
            x, y, w, h = (int(row[k]) for k in ("left", "top", "width", "height"))
            line = lines.setdefault(key, {"words": [], "boxes": [], "confidence": []})
            line["words"].append(row["text"])
            line["boxes"].append([x, y, x+w, y+h])
            line["confidence"].append(float(row["conf"]))
        result = []
        for line in lines.values():
            boxes = line["boxes"]
            result.append({"text": " ".join(line["words"]),
                           "box": [min(b[0] for b in boxes), min(b[1] for b in boxes),
                                   max(b[2] for b in boxes), max(b[3] for b in boxes)],
                           "confidence": sum(line["confidence"])/len(line["confidence"])})
        return result, {"engine": "tesseract", "version": version, "languages": languages,
                        "confidence_scale": "Tesseract word confidence 0–100, line mean; not claim probability"}


def enqueue(db, evidence):
    if settings.image_ocr_enabled and evidence.file_format in {"JPEG", "PNG", "PDF"}:
        db.add(OcrWork(id=generate_id("OCR"), evidence_id=evidence.id,
                       investigation_id=evidence.investigation_id, status="PENDING"))


def _pages(data, fmt):
    from PIL import Image
    if fmt != "PDF":
        validate_image(data, fmt)
        with Image.open(io.BytesIO(data)) as im:
            out = io.BytesIO()
            im.convert("RGB").save(out, format="PNG")
            yield 1, out.getvalue(), 1.0, "image_pixels", (0, 0), list(im.size)
        return
    import pymupdf
    with pymupdf.open(stream=data, filetype="pdf") as doc:
        count = 0
        for i, page in enumerate(doc):
            page.set_rotation(0)
            bounds = page.rect
            if not page.get_text().strip():
                regions = [bounds]
            else:
                # OCR large image regions only when they do not overlap embedded text.
                text_boxes = [pymupdf.Rect(b[:4]) for b in page.get_text("blocks") if b[6] == 0]
                regions = []
                for image in page.get_image_info():
                    rect = pymupdf.Rect(image["bbox"]) & bounds
                    if rect.is_empty or rect.get_area() < bounds.get_area() * 0.10:
                        continue
                    if any(not (rect & t).is_empty for t in text_boxes):
                        continue
                    regions.append(rect)
            for region in regions:
                count += 1
                if count > 20:
                    raise ValueError("PDF exceeds OCR region limit.")
                scale = 1.5
                if region.width * region.height * scale**2 > settings.ocr_max_pixels:
                    raise ValueError("PDF page exceeds OCR pixel limit.")
                pix = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), clip=region, alpha=False)
                yield i+1, pix.tobytes("png"), scale, "unrotated_pdf_points", (pix.x/scale, pix.y/scale), [bounds.width, bounds.height]


def process_one(factory, provider=None):
    """Claim with a compare-and-set lease; retry failures up to three times."""
    if not settings.image_ocr_enabled:
        return False
    provider = provider or TesseractProvider()
    with factory.begin() as db:
        from sqlalchemy import or_
        eligible = or_(OcrWork.status == "PENDING",
                       (OcrWork.status == "RUNNING") & (OcrWork.lease_until < now()))
        db.query(OcrWork).filter(OcrWork.status == "RUNNING", OcrWork.lease_until < now(),
                                 OcrWork.attempts >= 3).update(
            {"status": "FAILED", "error": "Worker lease expired after three attempts."}, synchronize_session=False)
        job = db.query(OcrWork).filter(eligible).order_by(OcrWork.created_at).first()
        if not job:
            return False
        jid, token = job.id, generate_id("LEASE")
        changed = db.query(OcrWork).filter(OcrWork.id == jid, eligible).update(
            {"status": "RUNNING", "lease_token": token,
             "lease_until": now()+timedelta(seconds=max(300, settings.ocr_timeout_seconds*10)),
             "attempts": OcrWork.attempts+1}, synchronize_session=False)
        if not changed:
            return False
        ev = db.get(EvidenceFile, job.evidence_id)
        eid, inv, fmt, digest, path, remote = ev.id, ev.investigation_id, ev.file_format, ev.sha256_hash, ev.working_path, ev.cloud_storage_path
        owner = ev.owner_uid
    try:
        if Path(path).is_file():
            data = Path(path).read_bytes()
        else:
            from app.services.storage_service import fetch_object_bytes
            data = fetch_object_bytes(remote)
        if not data or hashlib.sha256(data).hexdigest() != digest:
            raise ValueError("Working copy missing or integrity check failed.")
        from app.models.entities import OcrCache
        identity = provider.cache_identity() if isinstance(provider, TesseractProvider) else None
        cache_key = hashlib.sha256(repr((digest, fmt, identity, settings.ocr_languages,
                                         settings.ocr_max_pixels, "preprocess-v1")).encode()).hexdigest() if identity else None
        cached = None
        if cache_key:
            with factory() as db:
                entry = db.query(OcrCache).filter_by(owner_uid=owner, cache_key=cache_key).first()
                cached = entry.result if entry else None
        observations = cached if cached is not None else []
        if cached is None:
            deadline = time.monotonic() + 300
            for page, png, scale, units, origin, source_size in _pages(data, fmt):
                if time.monotonic() > deadline:
                    raise TimeoutError("OCR file time budget exceeded.")
                rows, engine = provider.extract(png)
                from PIL import Image
                with Image.open(io.BytesIO(png)) as im:
                    size = list(im.size)
                for row in rows:
                    box = [v / scale + origin[i % 2] for i, v in enumerate(row["box"])]
                    observations.append((row, dict(engine, page=page, box=box, units=units, raster_size=size, source_size=source_size,
                                                  preprocessing={"scale": scale, "rotation": 0, "origin": origin},
                                                  timestamp_source="displayed_text", timezone="unknown")))
                    if len(observations) > 10000:
                        raise ValueError("OCR observation limit exceeded.")
        with factory.begin() as db:
            job = db.query(OcrWork).filter_by(id=jid, lease_token=token, status="RUNNING").with_for_update().first()
            if not job:
                return False
            ev = db.get(EvidenceFile, eid)
            if cache_key and cached is None and not db.query(OcrCache).filter_by(owner_uid=owner, cache_key=cache_key).first():
                # Concurrent cache insertions must never fail the OCR result transaction.
                from sqlalchemy.exc import IntegrityError
                try:
                    with db.begin_nested():
                        db.add(OcrCache(id=generate_id("CACHE"), owner_uid=owner, cache_key=cache_key,
                                        result=observations))
                        db.flush()
                except IntegrityError:
                    pass
            idx = (db.query(EvidenceRecord).filter_by(evidence_id=eid).count())
            for row, prov in observations:
                rid = generate_id("REC")
                db.add(EvidenceRecord(id=rid, investigation_id=inv, evidence_id=eid,
                       source_filename=ev.original_filename, record_index=idx,
                       page_or_row=f"OCR page {prov['page']} line {idx}",
                       content="Displayed text: " + row["text"],
                       structured_json={"kind": "ocr_displayed_text", "ocr": prov}))
                db.flush()
                db.add(OcrObservation(id=generate_id("OBS"), work_id=jid, evidence_id=eid,
                       investigation_id=inv, record_id=rid, original_text=row["text"],
                       normalized_value=" ".join(row["text"].split()), confidence=row["confidence"],
                       provenance=prov))
                idx += 1
            ev.metadata_json = {**(ev.metadata_json or {}), "ocr_status": "COMPLETED",
                                "analysis_stale": True, "analysis_revision": generate_id("REV")}
            ev.extraction_status = "EXTRACTED" if observations or ev.extracted_text else "PARTIAL"
            ev.processing_status = "PROCESSED"
            job.status, job.error, job.lease_until = "COMPLETED", "", None
    except Exception as exc:
        with factory.begin() as db:
            job = db.query(OcrWork).filter_by(id=jid, lease_token=token, status="RUNNING").first()
            if job:
                job.status = "UNAVAILABLE" if isinstance(exc, FileNotFoundError) else ("PENDING" if job.attempts < 3 else "FAILED")
                job.error = type(exc).__name__ + ": " + str(exc)[:200]
                job.lease_until = None
    return True


if __name__ == "__main__":
    import sys
    import time
    from app.database import SessionLocal, ensure_runtime_initialized
    if sys.argv[1:] != ["worker"]:
        raise SystemExit("Usage: python -m app.services.image_ocr worker")
    ensure_runtime_initialized()
    while settings.image_ocr_enabled:
        if not process_one(SessionLocal):
            time.sleep(5)
