"""Evidence ingestion service: validation, SHA-256 hashing, original preservation, working copy."""

from datetime import datetime
import shutil
from pathlib import Path
from typing import List, Optional, Tuple

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from app.config import settings
from app.models.entities import EvidenceFile, EvidenceRecord, Investigation
from app.services.extraction_service import extract_evidence_content
from app.services.integrity_service import compute_sha256_bytes
from app.services.provenance_service import log_provenance_event
from app.utils.security import generate_id, resolve_safe_path, sanitize_filename


ALLOWED_EXTENSIONS = {
    ".pdf": ("PDF", {"application/pdf", "application/octet-stream", "application/x-pdf"}),
    ".eml": ("EML", {"message/rfc822", "text/plain", "application/octet-stream"}),
    ".txt": ("TXT", {"text/plain", "application/octet-stream"}),
    ".csv": ("CSV", {"text/csv", "text/plain", "application/vnd.ms-excel", "application/octet-stream"}),
    ".docx": (
        "DOCX",
        {
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            "application/octet-stream",
            "application/zip",
        },
    ),
}


def allowed_extensions():
    images = {".jpg": ("JPEG", {"image/jpeg"}), ".jpeg": ("JPEG", {"image/jpeg"}), ".png": ("PNG", {"image/png"})}
    return {**ALLOWED_EXTENSIONS, **(images if settings.image_ocr_enabled else {})}


def validate_upload_payload(
    filename: str,
    content_type: str,
    raw_bytes: bytes,
    *,
    max_file_size_bytes: Optional[int] = None,
) -> Tuple[str, str]:
    """Validate file extension, MIME type, size limit, and magic-byte structure."""
    safe_name = sanitize_filename(filename)
    ext = Path(safe_name).suffix.lower()
    allowed = allowed_extensions()
    if ext not in allowed:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Unsupported file extension '{ext}'. Allowed formats: PDF, EML, TXT, CSV, DOCX.",
        )

    file_format, allowed_mimes = allowed[ext]
    mime = (content_type or "application/octet-stream").split(";")[0].strip().lower()
    if mime not in allowed_mimes:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Invalid MIME type '{mime}' for {file_format} file.",
        )

    if len(raw_bytes) == 0:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Uploaded file is empty (0 bytes).",
        )

    effective_max_bytes = max_file_size_bytes or settings.max_file_size_bytes
    if len(raw_bytes) > effective_max_bytes:
        limit_mb = round(effective_max_bytes / (1024 * 1024), 1)
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail=f"File exceeds maximum allowed size of {limit_mb:g} MB.",
        )

    # Magic-byte sanity validation to block disguised/invalid binaries
    if file_format == "PDF" and not raw_bytes.lstrip()[:5].startswith(b"%PDF-"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid PDF header: file does not start with %PDF- signature.",
        )
    if file_format == "DOCX" and not raw_bytes[:4].startswith(b"PK\x03\x04"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid DOCX header: expected ZIP container signature.",
        )
    if file_format in {"TXT", "CSV", "EML"} and b"\x00" in raw_bytes[:4096]:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Binary null bytes detected in text-based {file_format} upload.",
        )

    if file_format in {"JPEG", "PNG"}:
        try:
            from app.services.image_ocr import validate_image
            validate_image(raw_bytes, file_format)
        except ImportError as exc:
            raise HTTPException(503, "Image decoding support is unavailable.") from exc
        except Exception as exc:
            raise HTTPException(400, "Invalid or oversized image.") from exc

    return safe_name, file_format


def ingest_evidence_bytes(
    db: Session,
    investigation: Investigation,
    filename: str,
    content_type: str,
    raw_bytes: bytes,
    owner_uid: str = "local-default",
    storage_mode: str = "LOCAL",
    cloud_storage_path: str | None = None,
    *,
    parent_archive_id: Optional[str] = None,
    parent_archive_sha256: Optional[str] = None,
    archive_relative_path: Optional[str] = None,
    extracted_at: Optional[datetime] = None,
    auto_commit: bool = True,
    created_cloud_refs: Optional[List[str]] = None,
    created_disk_paths: Optional[List[Path]] = None,
    max_file_size_bytes: Optional[int] = None,
) -> EvidenceFile:
    """Ingest raw file bytes safely: hash, store immutable original, copy to working, extract."""
    from app.services.storage_service import sanitize_owner_segment

    safe_name, file_format = validate_upload_payload(
        filename, content_type, raw_bytes, max_file_size_bytes=max_file_size_bytes
    )
    evidence_id = generate_id("EVD")
    sha256_hash = compute_sha256_bytes(raw_bytes)

    owner_seg = sanitize_owner_segment(owner_uid)
    orig_dir = resolve_safe_path(settings.originals_dir, owner_seg, investigation.id)
    work_dir = resolve_safe_path(settings.working_dir, owner_seg, investigation.id)
    orig_dir.mkdir(parents=True, exist_ok=True)
    work_dir.mkdir(parents=True, exist_ok=True)

    stored_filename = f"{evidence_id}_{safe_name}"
    original_path = resolve_safe_path(orig_dir, stored_filename)
    working_path = resolve_safe_path(work_dir, stored_filename)

    # Write immutable original first, then duplicate to working copy
    original_path.write_bytes(raw_bytes)
    if created_disk_paths is not None:
        created_disk_paths.append(original_path)
    shutil.copy2(original_path, working_path)
    if created_disk_paths is not None:
        created_disk_paths.append(working_path)

    effective_storage_mode = storage_mode if storage_mode in {"LOCAL", "CLOUD"} else "LOCAL"
    effective_cloud_path = None
    if settings.is_durable_object_storage:
        from app.services.storage_service import build_object_key, store_object_bytes

        mime = content_type or "application/octet-stream"
        orig_key = build_object_key("originals", investigation.id, stored_filename, owner_uid=owner_uid)
        work_key = build_object_key("working", investigation.id, stored_filename, owner_uid=owner_uid)
        _, orig_ref = store_object_bytes(orig_key, raw_bytes, mime)
        if orig_ref and created_cloud_refs is not None:
            created_cloud_refs.append(orig_ref)
        _, work_ref = store_object_bytes(work_key, raw_bytes, mime)
        if work_ref and created_cloud_refs is not None:
            created_cloud_refs.append(work_ref)
        if orig_ref:
            effective_storage_mode = "CLOUD"
            effective_cloud_path = orig_ref

    evidence = EvidenceFile(
        id=evidence_id,
        owner_uid=owner_uid,
        investigation_id=investigation.id,
        original_filename=safe_name,
        file_format=file_format,
        mime_type=content_type or "application/octet-stream",
        file_size=len(raw_bytes),
        sha256_hash=sha256_hash,
        original_path=str(original_path),
        working_path=str(working_path),
        storage_mode=effective_storage_mode,
        cloud_storage_path=effective_cloud_path,
        is_archive_container=False,
        parent_archive_id=parent_archive_id,
        parent_archive_sha256=parent_archive_sha256,
        archive_relative_path=archive_relative_path,
        extracted_at=extracted_at,
        processing_status="UPLOADED",
        extraction_status="PENDING",
        extracted_text="",
        metadata_json={},
    )
    db.add(evidence)
    db.flush()

    upload_details = {"original_filename": safe_name, "file_format": file_format, "file_size": len(raw_bytes)}
    if parent_archive_id:
        upload_details.update(
            {
                "parent_archive_id": parent_archive_id,
                "parent_archive_sha256": parent_archive_sha256,
                "archive_relative_path": archive_relative_path,
            }
        )

    log_provenance_event(
        db,
        investigation_id=investigation.id,
        evidence_id=evidence.id,
        owner_uid=owner_uid,
        action_type="EXTRACTED_FROM_ARCHIVE" if parent_archive_id else "UPLOADED",
        title=(
            f"Extracted '{safe_name}' from archive {parent_archive_id} ({file_format}, {len(raw_bytes)} bytes)"
            if parent_archive_id
            else f"Uploaded '{safe_name}' ({file_format}, {len(raw_bytes)} bytes) and assigned ID {evidence.id}"
        ),
        integrity_status="VERIFIED",
        sha256_hash=sha256_hash,
        actor="TraceMind Archive Extractor" if parent_archive_id else "Local Investigator",
        details=upload_details,
    )
    log_provenance_event(
        db,
        investigation_id=investigation.id,
        evidence_id=evidence.id,
        owner_uid=owner_uid,
        action_type="SHA256_RECORDED",
        title=f"Computed SHA-256 fingerprint & isolated immutable original for '{safe_name}'",
        integrity_status="VERIFIED",
        sha256_hash=sha256_hash,
        actor="TraceMind Ingestion",
        details={"sha256_hash": sha256_hash, "original_path": str(original_path)},
    )
    log_provenance_event(
        db,
        investigation_id=investigation.id,
        evidence_id=evidence.id,
        owner_uid=owner_uid,
        action_type="WORKING_COPY_CREATED",
        title=f"Created isolated working copy for '{safe_name}'",
        integrity_status="VERIFIED",
        sha256_hash=sha256_hash,
        actor="TraceMind Ingestion",
        details={"working_path": str(working_path)},
    )

    try:
        if file_format in {"JPEG", "PNG"}:
            full_text, metadata, extracted_records = "", {"ocr_status": "PENDING"}, []
        else:
            full_text, metadata, extracted_records = extract_evidence_content(working_path, file_format)
        if parent_archive_id:
            metadata = {
                **metadata,
                "parent_archive_id": parent_archive_id,
                "parent_archive_sha256": parent_archive_sha256,
                "archive_relative_path": archive_relative_path,
                "extracted_at": extracted_at.isoformat() if extracted_at else None,
            }
        evidence.extracted_text = full_text
        evidence.metadata_json = metadata
        evidence.extraction_status = "EXTRACTED" if extracted_records or full_text else "PARTIAL"
        evidence.processing_status = "PROCESSED"

        for rec_data in extracted_records:
            rec = EvidenceRecord(
                id=generate_id("REC"),
                investigation_id=investigation.id,
                evidence_id=evidence.id,
                source_filename=safe_name,
                record_index=rec_data["record_index"],
                page_or_row=rec_data["page_or_row"],
                timestamp_raw=rec_data["timestamp_raw"],
                timestamp_normalized=rec_data["timestamp_normalized"],
                timezone_detected=rec_data["timezone_detected"],
                content=rec_data["content"],
                structured_json=rec_data["structured_json"],
            )
            db.add(rec)
        log_provenance_event(
            db,
            investigation_id=investigation.id,
            evidence_id=evidence.id,
            owner_uid=owner_uid,
            action_type="TEXT_EXTRACTED",
            title=f"Text extraction {evidence.extraction_status} ({len(extracted_records)} records) for '{safe_name}'",
            integrity_status="VERIFIED",
            sha256_hash=sha256_hash,
            actor="TraceMind Extractor",
            details={"records_extracted": len(extracted_records), "extraction_status": evidence.extraction_status},
        )
    except Exception as exc:
        evidence.extraction_status = "FAILED"
        evidence.processing_status = "FAILED"
        evidence.error_message = str(exc)
        log_provenance_event(
            db,
            investigation_id=investigation.id,
            evidence_id=evidence.id,
            owner_uid=owner_uid,
            action_type="TEXT_EXTRACTED",
            title=f"Text extraction FAILED for '{safe_name}'",
            integrity_status="N/A",
            sha256_hash=sha256_hash,
            actor="TraceMind Extractor",
            details={"error": str(exc)},
        )

    if settings.image_ocr_enabled and evidence.processing_status != "FAILED":
        from app.services.image_ocr import enqueue
        enqueue(db, evidence)

    if auto_commit:
        db.commit()
        db.refresh(evidence)
    else:
        db.flush()
    return evidence
