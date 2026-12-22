"""Secure ZIP evidence archive validation, extraction preview, staging, and atomic registration."""

from datetime import datetime, timedelta, timezone
import io
import json
import logging
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import tempfile
from typing import Any, Callable, Dict, List, Optional, Tuple
import uuid
import zipfile

from fastapi import HTTPException, status
from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.config import settings
from app.models.entities import ArchiveStagingSession, EvidenceFile, Investigation
from app.services.ingestion_service import allowed_extensions, ingest_evidence_bytes, validate_upload_payload
from app.services.integrity_service import compute_sha256_bytes
from app.services.provenance_service import log_provenance_event
from app.services.storage_service import (
    build_object_key,
    create_supabase_signed_upload_url,
    delete_object_pair,
    delete_staging_object,
    fetch_object_bytes,
    sanitize_owner_segment,
    store_object_bytes,
)
from app.utils.security import generate_id, resolve_safe_path, sanitize_filename

logger = logging.getLogger(__name__)

NESTED_ARCHIVE_EXTS = {".zip", ".tar", ".gz", ".tgz", ".bz2", ".xz", ".7z", ".rar"}
DRIVE_PREFIX_RE = re.compile(r"^[A-Za-z]:")
EXECUTABLE_MAGIC_PREFIXES = (b"MZ", b"\x7fELF", b"\xfe\xed\xfa\xce", b"\xfe\xed\xfa\xcf", b"\xca\xfe\xba\xbe")
ZIP_LOCAL_MAGIC = (b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08")

FORMAT_DEFAULT_MIME = {
    "PDF": "application/pdf",
    "JPEG": "image/jpeg",
    "PNG": "image/png",
    "EML": "message/rfc822",
    "TXT": "text/plain",
    "CSV": "text/csv",
    "DOCX": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
}


def _as_utc(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def cleanup_expired_staging_sessions(db: Session, *, owner_uid: Optional[str] = None) -> Dict[str, int]:
    """Idempotently remove expired, cancelled, or rejected archive staging objects without touching registered evidence."""
    now_utc = datetime.now(timezone.utc)
    query = db.query(ArchiveStagingSession).filter(
        ArchiveStagingSession.cleaned_at.is_(None),
        or_(
            ArchiveStagingSession.status.in_(["CANCELLED", "EXPIRED", "REJECTED", "IMPORTED"]),
            ArchiveStagingSession.status.in_(["AUTHORIZED", "PREVIEWED"]),
        ),
    )
    if owner_uid:
        query = query.filter(ArchiveStagingSession.owner_uid == owner_uid)

    candidates = query.all()
    checked = 0
    cleaned = 0
    errors = 0
    for sess in candidates:
        if _live_signed_capability(sess, now_utc):
            continue
        exp = _as_utc(sess.expires_at)
        is_abandoned_expired = sess.status in {"AUTHORIZED", "PREVIEWED"} and exp is not None and exp <= now_utc
        if not is_abandoned_expired and sess.status not in {"CANCELLED", "EXPIRED", "REJECTED", "IMPORTED"}:
            continue
        checked += 1
        try:
            if sess.local_stage_dir:
                stage_path = Path(sess.local_stage_dir).resolve()
                allowed_root = settings.archive_staging_dir.resolve() / sanitize_owner_segment(sess.owner_uid)
                if not stage_path.is_relative_to(allowed_root):
                    raise ValueError("Staging path ownership mismatch")
                if stage_path.exists():
                    shutil.rmtree(stage_path, ignore_errors=True)
            if sess.storage_ref:
                from app.services.storage_service import assert_owned_object
                assert_owned_object(sess.storage_ref, sess.owner_uid, sess.investigation_id, "staging_archives")
                delete_staging_object(sess.storage_ref)
            if is_abandoned_expired:
                sess.status = "EXPIRED"
            sess.cleaned_at = now_utc
            cleaned += 1
        except Exception:
            errors += 1

    if checked > 0:
        db.commit()
    logger.info("Archive staging cleanup completed: checked=%d cleaned=%d errors=%d", checked, cleaned, errors)
    return {"checked": checked, "cleaned": cleaned, "errors": errors}


def _is_symlink_or_special_entry(info: zipfile.ZipInfo) -> bool:
    mode = (info.external_attr >> 16) & 0xFFFF
    if not mode:
        return False
    return bool(
        stat.S_ISLNK(mode)
        or stat.S_ISFIFO(mode)
        or stat.S_ISBLK(mode)
        or stat.S_ISCHR(mode)
        or stat.S_ISSOCK(mode)
    )


def _validate_archive_entry_path(raw_name: str, extract_root: Path) -> Tuple[Optional[str], Optional[str]]:
    """Validate and normalize an archive member path, blocking traversal and absolute paths."""
    if not raw_name or "\x00" in raw_name:
        return None, "Suspicious archive entry name containing empty or null bytes."
    if raw_name.startswith("/") or raw_name.startswith("\\") or DRIVE_PREFIX_RE.match(raw_name):
        return None, f"Absolute or drive-qualified path blocked: '{raw_name[:120]}'."

    unified = raw_name.replace("\\", "/")
    raw_segments = [seg for seg in unified.split("/") if seg not in ("", ".")]
    if not raw_segments or any(seg == ".." for seg in raw_segments):
        return None, f"Path traversal segment blocked: '{raw_name[:120]}'."

    try:
        resolve_safe_path(extract_root, *raw_segments)
    except ValueError:
        return None, f"Path resolves outside isolated extraction root: '{raw_name[:120]}'."

    return "/".join(raw_segments), None


def _is_valid_docx_package(raw_bytes: bytes) -> Tuple[bool, Optional[str]]:
    if not raw_bytes[:4].startswith(b"PK\x03\x04"):
        return False, "File does not start with OOXML ZIP signature."
    try:
        with zipfile.ZipFile(io.BytesIO(raw_bytes), "r") as zdoc:
            names = set(zdoc.namelist())
            if "[Content_Types].xml" not in names or not any(n.startswith("word/") for n in names):
                return False, "ZIP container disguised as .docx (missing [Content_Types].xml or word/ parts)."
    except zipfile.BadZipFile:
        return False, "Corrupted .docx container structure."
    return True, None


def _validate_extracted_content_strict(
    filename: str,
    ext: str,
    raw_bytes: bytes,
    *,
    max_single_file_bytes: Optional[int] = None,
) -> Tuple[Optional[str], Optional[str]]:
    """Strictly validate file content/magic bytes against declared extension without trusting name alone."""
    fmt, _ = allowed_extensions()[ext]
    mime = FORMAT_DEFAULT_MIME.get(fmt, "application/octet-stream")

    if len(raw_bytes) == 0:
        return None, "Extracted file is empty (0 bytes)."

    # Block compiled executables disguised under any extension
    if any(raw_bytes.startswith(sig) for sig in EXECUTABLE_MAGIC_PREFIXES):
        return None, f"Executable binary header rejected regardless of '{ext}' extension."

    # Block raw ZIP archives disguised as PDF/TXT/CSV/EML
    if fmt != "DOCX" and raw_bytes[:4].startswith(b"PK\x03\x04"):
        return None, f"Nested ZIP signature detected inside '{filename}'; nested archives are blocked."

    if fmt == "DOCX":
        ok_docx, err_docx = _is_valid_docx_package(raw_bytes)
        if not ok_docx:
            return None, err_docx

    try:
        validate_upload_payload(filename, mime, raw_bytes, max_file_size_bytes=max_single_file_bytes)
    except HTTPException as exc:
        return None, str(exc.detail)

    if fmt in {"TXT", "CSV", "EML"}:
        try:
            raw_bytes[:65536].decode("utf-8")
        except UnicodeDecodeError:
            try:
                raw_bytes[:65536].decode("latin-1")
            except UnicodeDecodeError:
                return None, f"Unreadable text encoding in {fmt} file."

    return fmt, None


def _stream_extract_entry(
    zf: zipfile.ZipFile,
    info: zipfile.ZipInfo,
    dest_path: Path,
    *,
    max_single_bytes: int,
    remaining_total_budget: int,
) -> Tuple[bytes, int]:
    """Read entry bytes incrementally in 64 KB chunks enforcing strict anti-ZIP-bomb byte limits."""
    buf = io.BytesIO()
    entry_read = 0
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    with zf.open(info, "r") as src, dest_path.open("wb") as disk_out:
        while True:
            chunk = src.read(65536)
            if not chunk:
                break
            entry_read += len(chunk)
            if entry_read > max_single_bytes:
                raise OverflowError("SINGLE_FILE_LIMIT_EXCEEDED")
            if entry_read > remaining_total_budget:
                raise OverflowError("TOTAL_ARCHIVE_LIMIT_EXCEEDED")
            buf.write(chunk)
            disk_out.write(chunk)
    return buf.getvalue(), entry_read


def _inspect_zip_entries(
    db: Session,
    investigation_id: str,
    zip_bytes: bytes,
    temp_dir: Path,
    *,
    max_compressed_bytes: Optional[int] = None,
    max_uncompressed_bytes: Optional[int] = None,
    max_file_count: Optional[int] = None,
    max_single_file_bytes: Optional[int] = None,
) -> Dict[str, Any]:
    """Inspect and validate all entries inside a ZIP archive using isolated temporary storage."""
    eff_max_compressed = max_compressed_bytes or settings.max_archive_compressed_bytes
    eff_max_uncompressed = max_uncompressed_bytes or settings.max_archive_uncompressed_bytes
    eff_max_file_count = max_file_count or settings.max_archive_file_count
    eff_max_single = max_single_file_bytes or settings.max_archive_single_file_bytes

    if len(zip_bytes) == 0:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Uploaded archive is empty (0 bytes).")
    if len(zip_bytes) > eff_max_compressed:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail=f"ZIP archive exceeds maximum compressed size of {round(eff_max_compressed / (1024 * 1024), 1):g} MB.",
        )
    if not zip_bytes[:4] in ZIP_LOCAL_MAGIC:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid ZIP archive header signature.",
        )

    existing_hashes: Dict[str, EvidenceFile] = {}
    for ev in (
        db.query(EvidenceFile)
        .filter(
            EvidenceFile.investigation_id == investigation_id,
            EvidenceFile.is_archive_container.is_(False),
        )
        .all()
    ):
        existing_hashes[ev.sha256_hash] = ev

    archive_sha = compute_sha256_bytes(zip_bytes)
    existing_archive = (
        db.query(EvidenceFile)
        .filter(
            EvidenceFile.investigation_id == investigation_id,
            EvidenceFile.is_archive_container.is_(True),
            EvidenceFile.sha256_hash == archive_sha,
        )
        .first()
    )

    try:
        zf = zipfile.ZipFile(io.BytesIO(zip_bytes), "r")
    except (zipfile.BadZipFile, zipfile.LargeZipFile) as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Corrupt or unreadable ZIP archive: {exc}")

    entries: List[Dict[str, Any]] = []
    valid_payloads: Dict[str, bytes] = {}
    seen_archive_paths: set[str] = set()
    seen_hashes_in_zip: Dict[str, str] = {}
    cumulative_uncompressed = 0
    has_encrypted_entries = False

    with zf:
        file_infos = [info for info in zf.infolist() if not info.is_dir()]
        if len(file_infos) == 0:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Archive is empty and contains no evidence files.",
            )
        if len(file_infos) > eff_max_file_count:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=(
                    f"Archive contains {len(file_infos)} files, exceeding the security limit of "
                    f"{eff_max_file_count} files per import."
                ),
            )

        for info in file_infos:
            raw_name = info.filename
            safe_rel_path, path_err = _validate_archive_entry_path(raw_name, temp_dir)
            base_name = sanitize_filename(PurePosixPath(raw_name.replace("\\", "/")).name or "entry")
            ext = Path(base_name).suffix.lower()

            if path_err or not safe_rel_path:
                entries.append(
                    {
                        "archive_path": raw_name[:255],
                        "filename": base_name,
                        "detected_format": None,
                        "compressed_size": int(info.compress_size or 0),
                        "file_size": int(info.file_size or 0),
                        "sha256_hash": None,
                        "validation_status": "REJECTED",
                        "reason": path_err or "Unsafe archive entry path.",
                    }
                )
                continue

            if safe_rel_path in seen_archive_paths:
                entries.append(
                    {
                        "archive_path": safe_rel_path,
                        "filename": base_name,
                        "detected_format": None,
                        "compressed_size": int(info.compress_size or 0),
                        "file_size": int(info.file_size or 0),
                        "sha256_hash": None,
                        "validation_status": "REJECTED",
                        "reason": "Duplicate relative path within archive.",
                    }
                )
                continue
            seen_archive_paths.add(safe_rel_path)

            if _is_symlink_or_special_entry(info):
                entries.append(
                    {
                        "archive_path": safe_rel_path,
                        "filename": base_name,
                        "detected_format": None,
                        "compressed_size": int(info.compress_size or 0),
                        "file_size": int(info.file_size or 0),
                        "sha256_hash": None,
                        "validation_status": "REJECTED",
                        "reason": "Symbolic link or special filesystem entry rejected for security.",
                    }
                )
                continue

            if bool(info.flag_bits & 0x1):
                has_encrypted_entries = True
                entries.append(
                    {
                        "archive_path": safe_rel_path,
                        "filename": base_name,
                        "detected_format": None,
                        "compressed_size": int(info.compress_size or 0),
                        "file_size": int(info.file_size or 0),
                        "sha256_hash": None,
                        "validation_status": "REJECTED",
                        "reason": "Encrypted / password-protected archive entry rejected.",
                    }
                )
                continue

            if ext in NESTED_ARCHIVE_EXTS:
                entries.append(
                    {
                        "archive_path": safe_rel_path,
                        "filename": base_name,
                        "detected_format": ext.lstrip(".").upper(),
                        "compressed_size": int(info.compress_size or 0),
                        "file_size": int(info.file_size or 0),
                        "sha256_hash": None,
                        "validation_status": "REJECTED",
                        "reason": f"Nested archive '{ext}' flagged and blocked (recursive extraction disabled).",
                    }
                )
                continue

            if ext not in allowed_extensions():
                entries.append(
                    {
                        "archive_path": safe_rel_path,
                        "filename": base_name,
                        "detected_format": ext.lstrip(".").upper() or None,
                        "compressed_size": int(info.compress_size or 0),
                        "file_size": int(info.file_size or 0),
                        "sha256_hash": None,
                        "validation_status": "SKIPPED",
                        "reason": f"Unsupported file format '{ext or 'none'}'. Allowed: PDF, EML, TXT, CSV, DOCX.",
                    }
                )
                continue

            if int(info.file_size or 0) > eff_max_single:
                entries.append(
                    {
                        "archive_path": safe_rel_path,
                        "filename": base_name,
                        "detected_format": allowed_extensions()[ext][0],
                        "compressed_size": int(info.compress_size or 0),
                        "file_size": int(info.file_size or 0),
                        "sha256_hash": None,
                        "validation_status": "REJECTED",
                        "reason": f"Declared file size exceeds {round(eff_max_single / (1024 * 1024), 1):g} MB per-file limit.",
                    }
                )
                continue

            remaining_budget = eff_max_uncompressed - cumulative_uncompressed
            dest_path = resolve_safe_path(temp_dir, *safe_rel_path.split("/"))
            try:
                raw_entry, actual_len = _stream_extract_entry(
                    zf,
                    info,
                    dest_path,
                    max_single_bytes=eff_max_single,
                    remaining_total_budget=remaining_budget,
                )
            except OverflowError as ov_err:
                code = str(ov_err)
                if code == "TOTAL_ARCHIVE_LIMIT_EXCEEDED":
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail=(
                            f"ZIP bomb protection triggered: total uncompressed size exceeds "
                            f"{round(eff_max_uncompressed / (1024 * 1024), 1):g} MB."
                        ),
                    )
                entries.append(
                    {
                        "archive_path": safe_rel_path,
                        "filename": base_name,
                        "detected_format": allowed_extensions()[ext][0],
                        "compressed_size": int(info.compress_size or 0),
                        "file_size": eff_max_single,
                        "sha256_hash": None,
                        "validation_status": "REJECTED",
                        "reason": f"Streamed file exceeded {round(eff_max_single / (1024 * 1024), 1):g} MB per-file limit.",
                    }
                )
                continue
            except RuntimeError as rt_err:
                # zipfile raises RuntimeError for encrypted entries without a password
                if "encrypted" in str(rt_err).lower():
                    has_encrypted_entries = True
                    entries.append(
                        {
                            "archive_path": safe_rel_path,
                            "filename": base_name,
                            "detected_format": None,
                            "compressed_size": int(info.compress_size or 0),
                            "file_size": int(info.file_size or 0),
                            "sha256_hash": None,
                            "validation_status": "REJECTED",
                            "reason": "Encrypted / password-protected archive entry rejected.",
                        }
                    )
                    continue
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"Failed to read archive entry '{safe_rel_path}': {rt_err}",
                )
            except zipfile.BadZipFile as bz_err:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"Corrupted ZIP stream detected in entry '{safe_rel_path}': {bz_err}",
                )

            cumulative_uncompressed += actual_len

            entry_ratio = actual_len / max(int(info.compress_size or 1), 1)
            archive_ratio = cumulative_uncompressed / max(len(zip_bytes), 1)
            if (actual_len > 256 * 1024 and entry_ratio > settings.max_archive_compression_ratio) or (
                cumulative_uncompressed > 512 * 1024 and archive_ratio > settings.max_archive_compression_ratio
            ):
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=(
                        f"ZIP bomb protection triggered: suspicious compression ratio "
                        f"({max(entry_ratio, archive_ratio):.1f}x > {settings.max_archive_compression_ratio:.0f}x limit)."
                    ),
                )

            fmt, content_err = _validate_extracted_content_strict(
                base_name, ext, raw_entry, max_single_file_bytes=eff_max_single
            )
            if content_err or not fmt:
                entries.append(
                    {
                        "archive_path": safe_rel_path,
                        "filename": base_name,
                        "detected_format": allowed_extensions()[ext][0],
                        "compressed_size": int(info.compress_size or 0),
                        "file_size": actual_len,
                        "sha256_hash": None,
                        "validation_status": "REJECTED",
                        "reason": content_err or "Invalid file content.",
                    }
                )
                continue

            entry_sha = compute_sha256_bytes(raw_entry)
            if entry_sha in existing_hashes:
                dup_ev = existing_hashes[entry_sha]
                entries.append(
                    {
                        "archive_path": safe_rel_path,
                        "filename": base_name,
                        "detected_format": fmt,
                        "compressed_size": int(info.compress_size or 0),
                        "file_size": actual_len,
                        "sha256_hash": entry_sha,
                        "validation_status": "DUPLICATE",
                        "reason": f"Already registered in investigation as '{dup_ev.original_filename}' ({dup_ev.id}).",
                        "duplicate_evidence_id": dup_ev.id,
                        "duplicate_filename": dup_ev.original_filename,
                    }
                )
                continue

            if entry_sha in seen_hashes_in_zip:
                entries.append(
                    {
                        "archive_path": safe_rel_path,
                        "filename": base_name,
                        "detected_format": fmt,
                        "compressed_size": int(info.compress_size or 0),
                        "file_size": actual_len,
                        "sha256_hash": entry_sha,
                        "validation_status": "DUPLICATE",
                        "reason": f"Duplicate SHA-256 content matching '{seen_hashes_in_zip[entry_sha]}' inside this archive.",
                        "duplicate_filename": seen_hashes_in_zip[entry_sha],
                    }
                )
                continue

            seen_hashes_in_zip[entry_sha] = safe_rel_path
            valid_payloads[safe_rel_path] = raw_entry
            entries.append(
                {
                    "archive_path": safe_rel_path,
                    "filename": base_name,
                    "detected_format": fmt,
                    "compressed_size": int(info.compress_size or 0),
                    "file_size": actual_len,
                    "sha256_hash": entry_sha,
                    "validation_status": "VALID",
                    "reason": f"Validated {fmt} evidence ready for registration.",
                }
            )

    supported_files = sum(1 for e in entries if e["validation_status"] == "VALID")
    unsupported_files = sum(1 for e in entries if e["validation_status"] == "SKIPPED")
    rejected_files = sum(1 for e in entries if e["validation_status"] == "REJECTED")
    duplicate_files = sum(1 for e in entries if e["validation_status"] == "DUPLICATE")

    can_import = supported_files > 0
    rejection_reason: Optional[str] = None
    if has_encrypted_entries and not can_import:
        rejection_reason = "Archive contains encrypted/password-protected entries and no valid unencrypted evidence."
    elif not can_import:
        rejection_reason = (
            "Archive contains no new valid supported evidence files "
            f"(supported={supported_files}, skipped={unsupported_files}, rejected={rejected_files}, duplicate={duplicate_files})."
        )

    return {
        "archive_sha256": archive_sha,
        "archive_duplicate_evidence_id": existing_archive.id if existing_archive else None,
        "detected_files": len(entries),
        "supported_files": supported_files,
        "unsupported_files": unsupported_files,
        "rejected_files": rejected_files,
        "duplicate_files": duplicate_files,
        "total_uncompressed_size": cumulative_uncompressed,
        "has_encrypted_entries": has_encrypted_entries,
        "can_import": can_import,
        "rejection_reason": rejection_reason,
        "entries": entries,
        "valid_payloads": valid_payloads,
    }


def _stage_archive_local_and_optional_blob(
    investigation_id: str,
    staging_id: str,
    zip_bytes: bytes,
    archive_name: str,
    owner_uid: Optional[str] = None,
) -> Tuple[str, Optional[str]]:
    owner_seg = sanitize_owner_segment(owner_uid) if owner_uid else "shared"
    stage_dir = resolve_safe_path(settings.archive_staging_dir, owner_seg, f"{investigation_id}_{staging_id}")
    stage_dir.mkdir(parents=True, exist_ok=True)
    (stage_dir / "archive.zip").write_bytes(zip_bytes)
    remote_ref: Optional[str] = None
    if settings.is_durable_object_storage:
        stage_key = build_object_key(
            "staging_archives", investigation_id, f"{staging_id}_{archive_name}", owner_uid=owner_uid
        )
        _, remote_ref = store_object_bytes(stage_key, zip_bytes, "application/zip")
    (stage_dir / "meta.json").write_text(
        json.dumps({"archive_filename": archive_name, "remote_ref": remote_ref}),
        encoding="utf-8",
    )
    return str(stage_dir), remote_ref


def _validate_zip_upload_request(
    filename: str,
    content_type: str,
    file_size: int,
    *,
    max_compressed_bytes: Optional[int] = None,
) -> Tuple[str, str]:
    safe_zip_name = sanitize_filename(filename or "evidence_archive.zip")
    if Path(safe_zip_name).suffix.lower() != ".zip":
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Only .zip archive files are supported.")
    mime = (content_type or "application/zip").split(";")[0].strip().lower()
    if mime not in {"application/zip", "application/x-zip-compressed", "multipart/x-zip", "application/octet-stream"}:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Invalid MIME type '{mime}' for ZIP archive.")
    if file_size <= 0:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Uploaded archive is empty (0 bytes).")
    eff_max_compressed = max_compressed_bytes or settings.max_archive_compressed_bytes
    if file_size > eff_max_compressed:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail=f"ZIP archive exceeds maximum compressed size of {round(eff_max_compressed / (1024 * 1024), 1):g} MB.",
        )
    return safe_zip_name, mime


def create_archive_upload_session(
    db: Session,
    investigation: Investigation,
    *,
    filename: str,
    file_size: int,
    content_type: str,
    owner_uid: str,
    max_compressed_bytes: Optional[int] = None,
) -> Dict[str, Any]:
    """Issue a short-lived server-authorized staging session (and signed Supabase upload URL when enabled)."""

    eff_max_compressed = max_compressed_bytes or settings.max_archive_compressed_bytes
    safe_zip_name, _ = _validate_zip_upload_request(
        filename, content_type, file_size, max_compressed_bytes=eff_max_compressed
    )
    staging_id = generate_id("STG")
    now_utc = datetime.now(timezone.utc)
    expires_at = now_utc + timedelta(seconds=settings.archive_staged_ttl_seconds)

    if settings.active_object_storage_backend == "supabase":
        expires_at = now_utc + timedelta(hours=2, minutes=5)
        key = build_object_key(
            "staging_archives", investigation.id, f"{staging_id}/{safe_zip_name}", owner_uid=owner_uid
        )
        signed = create_supabase_signed_upload_url(key)
        sess = ArchiveStagingSession(
            id=staging_id,
            investigation_id=investigation.id,
            owner_uid=owner_uid,
            archive_filename=safe_zip_name,
            expected_size=eff_max_compressed,
            storage_backend="supabase",
            storage_ref=signed["storage_ref"],
            status="AUTHORIZED",
            expires_at=expires_at,
        )
        db.add(sess)
        db.commit()
        return {
            "staging_id": staging_id,
            "investigation_id": investigation.id,
            "upload_mode": "direct_supabase",
            "upload_url": signed["upload_url"],
            "archive_filename": safe_zip_name,
            "expires_at": expires_at,
            "max_archive_compressed_bytes": eff_max_compressed,
        }

    db.commit()
    return {
        "staging_id": staging_id,
        "investigation_id": investigation.id,
        "upload_mode": "multipart_fallback",
        "upload_url": None,
        "archive_filename": safe_zip_name,
        "expires_at": expires_at,
        "max_archive_compressed_bytes": eff_max_compressed,
    }


def _live_signed_capability(sess, now):
    return bool(sess.storage_ref and f"/{sess.id}/" in sess.storage_ref
                and sess.storage_backend == "supabase" and _as_utc(sess.expires_at) > now)


def _cleanup_staging_artifacts(sess: ArchiveStagingSession) -> None:
    if _live_signed_capability(sess, datetime.now(timezone.utc)):
        return
    if sess.local_stage_dir:
        shutil.rmtree(Path(sess.local_stage_dir), ignore_errors=True)
    if sess.storage_ref:
        try:
            delete_staging_object(sess.storage_ref)
        except Exception:
            pass


def _get_valid_staging_session(
    db: Session,
    *,
    investigation_id: str,
    staging_id: str,
    owner_uid: str,
    allowed_statuses: Tuple[str, ...],
) -> ArchiveStagingSession:
    if not re.fullmatch(r"[A-Za-z0-9_-]{8,64}", staging_id or ""):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid archive staging identifier.")
    sess = db.query(ArchiveStagingSession).filter(ArchiveStagingSession.id == staging_id).with_for_update().first()
    if not sess:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Archive staging session not found or expired. Please upload the ZIP archive again.",
        )
    if sess.owner_uid != owner_uid or sess.investigation_id != investigation_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Staging session does not belong to the requested investigation or workspace.",
        )
    now_utc = datetime.now(timezone.utc)
    exp = _as_utc(sess.expires_at)
    if exp is not None and exp <= now_utc:
        try:
            _cleanup_staging_artifacts(sess)
            sess.status = "EXPIRED"
            sess.cleaned_at = now_utc
            db.commit()
        except Exception:
            db.rollback()
        raise HTTPException(
            status_code=status.HTTP_410_GONE,
            detail="Archive upload capability has expired. Please start a new upload.",
        )
    if sess.status not in allowed_statuses:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Archive staging session is already in state '{sess.status}'.",
        )
    return sess


def preview_staged_zip_archive(
    db: Session,
    investigation: Investigation,
    *,
    staging_id: str,
    owner_uid: str,
    max_compressed_bytes: Optional[int] = None,
    max_uncompressed_bytes: Optional[int] = None,
    max_file_count: Optional[int] = None,
    max_single_file_bytes: Optional[int] = None,
) -> Dict[str, Any]:
    """Validate and preview an archive uploaded directly to private Supabase Storage via staging_id."""

    sess = _get_valid_staging_session(
        db,
        investigation_id=investigation.id,
        staging_id=staging_id,
        owner_uid=owner_uid,
        allowed_statuses=("AUTHORIZED", "PREVIEWED"),
    )
    expected_key_prefix = build_object_key(
        "staging_archives", investigation.id, f"{sess.id}/", owner_uid=owner_uid
    )
    expected_prefix = f"supabase://{settings.supabase_storage_bucket}/{expected_key_prefix}"
    if not sess.storage_ref or not sess.storage_ref.startswith(expected_prefix):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid staging object association.")

    raw_bytes = fetch_object_bytes(sess.storage_ref)
    if raw_bytes is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Uploaded archive binary not found in private storage. Please upload the file before previewing.",
        )

    try:
        with tempfile.TemporaryDirectory(prefix="tm_zip_preview_") as tmp_dir_str:
            inspection = _inspect_zip_entries(
                db,
                investigation.id,
                raw_bytes,
                Path(tmp_dir_str),
                max_compressed_bytes=max_compressed_bytes,
                max_uncompressed_bytes=max_uncompressed_bytes,
                max_file_count=max_file_count,
                max_single_file_bytes=max_single_file_bytes,
            )
    except HTTPException:
        _cleanup_staging_artifacts(sess)
        sess.status = "REJECTED"
        sess.cleaned_at = None if _live_signed_capability(sess, datetime.now(timezone.utc)) else datetime.now(timezone.utc)
        db.commit()
        raise

    sess.archive_sha256 = inspection["archive_sha256"]
    if not inspection["can_import"]:
        _cleanup_staging_artifacts(sess)
        sess.status = "REJECTED"
        sess.cleaned_at = None if _live_signed_capability(sess, datetime.now(timezone.utc)) else datetime.now(timezone.utc)
    else:
        sess.status = "PREVIEWED"
    db.commit()

    return {
        "preview_token": sess.id,
        "investigation_id": investigation.id,
        "archive_filename": sess.archive_filename,
        "archive_size": len(raw_bytes),
        "archive_sha256": inspection["archive_sha256"],
        "archive_duplicate_evidence_id": inspection["archive_duplicate_evidence_id"],
        "detected_files": inspection["detected_files"],
        "supported_files": inspection["supported_files"],
        "unsupported_files": inspection["unsupported_files"],
        "rejected_files": inspection["rejected_files"],
        "duplicate_files": inspection["duplicate_files"],
        "total_uncompressed_size": inspection["total_uncompressed_size"],
        "has_encrypted_entries": inspection["has_encrypted_entries"],
        "can_import": inspection["can_import"],
        "rejection_reason": inspection["rejection_reason"],
        "entries": inspection["entries"],
    }


def _load_staged_archive(
    db: Session,
    investigation_id: str,
    preview_token: str,
    owner_uid: str,
) -> Tuple[bytes, str, ArchiveStagingSession]:
    sess = _get_valid_staging_session(
        db,
        investigation_id=investigation_id,
        staging_id=preview_token,
        owner_uid=owner_uid,
        allowed_statuses=("AUTHORIZED", "PREVIEWED"),
    )

    if sess.local_stage_dir:
        zip_file = Path(sess.local_stage_dir) / "archive.zip"
        if zip_file.exists():
            return zip_file.read_bytes(), sess.archive_filename, sess

    if sess.storage_ref:
        fetched = fetch_object_bytes(sess.storage_ref)
        if fetched is not None:
            return fetched, sess.archive_filename, sess

    raise HTTPException(
        status_code=status.HTTP_404_NOT_FOUND,
        detail="Staged archive binary missing or expired. Please upload the ZIP archive again.",
    )


def preview_zip_archive(
    db: Session,
    investigation: Investigation,
    filename: str,
    content_type: str,
    raw_bytes: bytes,
    owner_uid: str = "local-default",
    *,
    max_compressed_bytes: Optional[int] = None,
    max_uncompressed_bytes: Optional[int] = None,
    max_file_count: Optional[int] = None,
    max_single_file_bytes: Optional[int] = None,
) -> Dict[str, Any]:
    """Validate and inspect a multipart ZIP archive in isolated temporary storage without registering DB evidence."""

    safe_zip_name, _ = _validate_zip_upload_request(
        filename, content_type, len(raw_bytes), max_compressed_bytes=max_compressed_bytes
    )

    with tempfile.TemporaryDirectory(prefix="tm_zip_preview_") as tmp_dir_str:
        inspection = _inspect_zip_entries(
            db,
            investigation.id,
            raw_bytes,
            Path(tmp_dir_str),
            max_compressed_bytes=max_compressed_bytes,
            max_uncompressed_bytes=max_uncompressed_bytes,
            max_file_count=max_file_count,
            max_single_file_bytes=max_single_file_bytes,
        )

    staging_id = generate_id("STG")
    now_utc = datetime.now(timezone.utc)
    expires_at = now_utc + timedelta(seconds=settings.archive_staged_ttl_seconds)

    if inspection["can_import"]:
        local_dir, remote_ref = _stage_archive_local_and_optional_blob(
            investigation.id, staging_id, raw_bytes, safe_zip_name, owner_uid=owner_uid
        )
        sess = ArchiveStagingSession(
            id=staging_id,
            investigation_id=investigation.id,
            owner_uid=owner_uid,
            archive_filename=safe_zip_name,
            expected_size=len(raw_bytes),
            archive_sha256=inspection["archive_sha256"],
            storage_backend=settings.active_object_storage_backend,
            storage_ref=remote_ref,
            local_stage_dir=local_dir,
            status="PREVIEWED",
            expires_at=expires_at,
        )
        db.add(sess)
        db.commit()

    return {
        "preview_token": staging_id,
        "investigation_id": investigation.id,
        "archive_filename": safe_zip_name,
        "archive_size": len(raw_bytes),
        "archive_sha256": inspection["archive_sha256"],
        "archive_duplicate_evidence_id": inspection["archive_duplicate_evidence_id"],
        "detected_files": inspection["detected_files"],
        "supported_files": inspection["supported_files"],
        "unsupported_files": inspection["unsupported_files"],
        "rejected_files": inspection["rejected_files"],
        "duplicate_files": inspection["duplicate_files"],
        "total_uncompressed_size": inspection["total_uncompressed_size"],
        "has_encrypted_entries": inspection["has_encrypted_entries"],
        "can_import": inspection["can_import"],
        "rejection_reason": inspection["rejection_reason"],
        "entries": inspection["entries"],
    }


def cancel_archive_preview(db: Session, investigation_id: str, preview_token: str, owner_uid: str) -> None:
    sess = db.query(ArchiveStagingSession).filter(ArchiveStagingSession.id == preview_token).first()
    if not sess:
        return
    if sess.owner_uid != owner_uid or sess.investigation_id != investigation_id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied for staging session.")
    if sess.status == "IMPORTED":
        return
    _cleanup_staging_artifacts(sess)
    sess.status = "CANCELLED"
    sess.cleaned_at = None if _live_signed_capability(sess, datetime.now(timezone.utc)) else datetime.now(timezone.utc)
    db.commit()


def import_zip_archive(
    db: Session,
    investigation: Investigation,
    *,
    preview_token: str,
    selected_paths: Optional[List[str]],
    owner_uid: str,
    storage_mode: str,
    enrich_fn: Callable[[Session, EvidenceFile], Any],
    max_compressed_bytes: Optional[int] = None,
    max_uncompressed_bytes: Optional[int] = None,
    max_file_count: Optional[int] = None,
    max_single_file_bytes: Optional[int] = None,
    before_register_fn: Optional[Callable[[int, int], None]] = None,
) -> Dict[str, Any]:
    """Confirm and register validated archive entries + preserve parent ZIP container atomically."""
    zip_bytes, archive_name, sess = _load_staged_archive(db, investigation.id, preview_token, owner_uid)

    all_created_cloud_refs: List[str] = []
    all_created_disk_paths: List[Path] = []
    extraction_ts = datetime.now(timezone.utc)

    try:
        with tempfile.TemporaryDirectory(prefix="tm_zip_import_") as tmp_dir_str:
            inspection = _inspect_zip_entries(
                db,
                investigation.id,
                zip_bytes,
                Path(tmp_dir_str),
                max_compressed_bytes=max_compressed_bytes,
                max_uncompressed_bytes=max_uncompressed_bytes,
                max_file_count=max_file_count,
                max_single_file_bytes=max_single_file_bytes,
            )
            if not inspection["can_import"]:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=inspection["rejection_reason"] or "Archive contains no valid supported evidence files.",
                )

            valid_entries = [e for e in inspection["entries"] if e["validation_status"] == "VALID"]
            if selected_paths is not None:
                selected_set = set(selected_paths)
                selected_entries = [e for e in valid_entries if e["archive_path"] in selected_set]
            else:
                selected_entries = valid_entries

            if not selected_entries:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="No valid archive entries selected for import.",
                )

            if before_register_fn is not None:
                total_selected_bytes = len(zip_bytes) + sum(int(e.get("file_size") or 0) for e in selected_entries)
                before_register_fn(len(selected_entries), total_selected_bytes)

            # 1. Preserve original ZIP container cleanly as an EvidenceFile container (never extracted as text)
            archive_id = generate_id("EVD")
            archive_sha = inspection["archive_sha256"]
            owner_seg = sanitize_owner_segment(owner_uid)
            orig_dir = resolve_safe_path(settings.originals_dir, owner_seg, investigation.id)
            work_dir = resolve_safe_path(settings.working_dir, owner_seg, investigation.id)
            orig_dir.mkdir(parents=True, exist_ok=True)
            work_dir.mkdir(parents=True, exist_ok=True)

            stored_zip_name = f"{archive_id}_{archive_name}"
            archive_orig_path = resolve_safe_path(orig_dir, stored_zip_name)
            archive_work_path = resolve_safe_path(work_dir, stored_zip_name)
            archive_orig_path.write_bytes(zip_bytes)
            all_created_disk_paths.append(archive_orig_path)
            shutil.copy2(archive_orig_path, archive_work_path)
            all_created_disk_paths.append(archive_work_path)

            eff_storage_mode = storage_mode if storage_mode in {"LOCAL", "CLOUD"} else "LOCAL"
            archive_cloud_ref: Optional[str] = None
            if settings.is_durable_object_storage:
                orig_key = build_object_key("originals", investigation.id, stored_zip_name, owner_uid=owner_uid)
                work_key = build_object_key("working", investigation.id, stored_zip_name, owner_uid=owner_uid)
                _, archive_cloud_ref = store_object_bytes(orig_key, zip_bytes, "application/zip")
                if archive_cloud_ref:
                    all_created_cloud_refs.append(archive_cloud_ref)
                    eff_storage_mode = "CLOUD"
                _, archive_work_ref = store_object_bytes(work_key, zip_bytes, "application/zip")
                if archive_work_ref:
                    all_created_cloud_refs.append(archive_work_ref)

            archive_ev = EvidenceFile(
                id=archive_id,
                owner_uid=owner_uid,
                investigation_id=investigation.id,
                original_filename=archive_name,
                file_format="ZIP",
                mime_type="application/zip",
                file_size=len(zip_bytes),
                sha256_hash=archive_sha,
                original_path=str(archive_orig_path),
                working_path=str(archive_work_path),
                storage_mode=eff_storage_mode,
                cloud_storage_path=archive_cloud_ref,
                is_archive_container=True,
                extracted_at=extraction_ts,
                processing_status="CONTAINER",
                extraction_status="CONTAINER_PRESERVED",
                extracted_text="",
                metadata_json={
                    "archive_container": True,
                    "detected_files": inspection["detected_files"],
                    "supported_files": inspection["supported_files"],
                    "unsupported_files": inspection["unsupported_files"],
                    "rejected_files": inspection["rejected_files"],
                    "duplicate_files": inspection["duplicate_files"],
                },
            )
            db.add(archive_ev)
            db.flush()

            log_provenance_event(
                db,
                investigation_id=investigation.id,
                evidence_id=archive_ev.id,
                owner_uid=owner_uid,
                action_type="ARCHIVE_UPLOADED",
                title=f"Uploaded ZIP archive container '{archive_name}' ({len(zip_bytes)} bytes)",
                integrity_status="VERIFIED",
                sha256_hash=archive_sha,
                actor="Local Investigator",
                details={
                    "archive_filename": archive_name,
                    "archive_size": len(zip_bytes),
                    "detected_files": inspection["detected_files"],
                },
            )
            log_provenance_event(
                db,
                investigation_id=investigation.id,
                evidence_id=archive_ev.id,
                owner_uid=owner_uid,
                action_type="SHA256_RECORDED",
                title=f"Recorded SHA-256 fingerprint for ZIP archive '{archive_name}'",
                integrity_status="VERIFIED",
                sha256_hash=archive_sha,
                actor="TraceMind Ingestion",
                details={"sha256_hash": archive_sha},
            )

            # 2. Register each selected extracted file inside a savepoint so partial failures never corrupt DB or leak orphans
            imported_children: List[EvidenceFile] = []
            failed_items: List[Dict[str, str]] = []
            for entry in selected_entries:
                rel_path = entry["archive_path"]
                entry_bytes = inspection["valid_payloads"][rel_path]
                child_cloud_refs: List[str] = []
                child_disk_paths: List[Path] = []
                mime = FORMAT_DEFAULT_MIME.get(entry["detected_format"], "application/octet-stream")
                try:
                    with db.begin_nested():
                        child_ev = ingest_evidence_bytes(
                            db=db,
                            investigation=investigation,
                            filename=entry["filename"],
                            content_type=mime,
                            raw_bytes=entry_bytes,
                            owner_uid=owner_uid,
                            storage_mode=eff_storage_mode,
                            parent_archive_id=archive_ev.id,
                            parent_archive_sha256=archive_sha,
                            archive_relative_path=rel_path,
                            extracted_at=extraction_ts,
                            auto_commit=False,
                            created_cloud_refs=child_cloud_refs,
                            created_disk_paths=child_disk_paths,
                            max_file_size_bytes=max_single_file_bytes,
                        )
                    all_created_cloud_refs.extend(child_cloud_refs)
                    all_created_disk_paths.extend(child_disk_paths)
                    imported_children.append(child_ev)
                except Exception as child_exc:
                    for ref in child_cloud_refs:
                        try:
                            delete_object_pair(ref)
                        except Exception:
                            pass
                    for dpath in child_disk_paths:
                        try:
                            dpath.unlink(missing_ok=True)
                        except Exception:
                            pass
                    failed_items.append(
                        {
                            "archive_path": rel_path,
                            "filename": entry["filename"],
                            "reason": str(child_exc),
                        }
                    )

            if len(imported_children) == 0:
                # Roll back parent archive + cloud objects cleanly so zero orphans remain
                db.rollback()
                for ref in all_created_cloud_refs:
                    try:
                        delete_object_pair(ref)
                    except Exception:
                        pass
                for dpath in all_created_disk_paths:
                    try:
                        dpath.unlink(missing_ok=True)
                    except Exception:
                        pass
                raise HTTPException(
                    status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                    detail="Archive import failed: none of the selected files could be stored or registered.",
                )

            archive_ev.metadata_json = {
                **(archive_ev.metadata_json or {}),
                "imported_child_count": len(imported_children),
                "imported_child_ids": [c.id for c in imported_children],
                "failed_count": len(failed_items),
            }
            log_provenance_event(
                db,
                investigation_id=investigation.id,
                evidence_id=archive_ev.id,
                owner_uid=owner_uid,
                action_type="ARCHIVE_EXTRACTED",
                title=(
                    f"Extracted & registered {len(imported_children)} evidence file(s) from '{archive_name}' "
                    f"(skipped={inspection['unsupported_files']}, duplicates={inspection['duplicate_files']}, failed={len(failed_items)})"
                ),
                integrity_status="VERIFIED",
                sha256_hash=archive_sha,
                actor="TraceMind Archive Extractor",
                details={
                    "imported_evidence_ids": [c.id for c in imported_children],
                    "failed_items": failed_items,
                },
            )

            sess.status = "IMPORTED"
            sess.cleaned_at = None if _live_signed_capability(sess, datetime.now(timezone.utc)) else datetime.now(timezone.utc)
            db.commit()
            db.refresh(archive_ev)
            for child in imported_children:
                db.refresh(child)

            # Remove staging files only after DB transaction commits cleanly
            _cleanup_staging_artifacts(sess)

            return {
                "investigation_id": investigation.id,
                "archive_evidence": enrich_fn(db, archive_ev),
                "extracted_evidence": [enrich_fn(db, c) for c in imported_children],
                "imported_count": len(imported_children),
                "skipped_count": inspection["unsupported_files"],
                "failed_count": len(failed_items),
                "duplicate_count": inspection["duplicate_files"],
                "rejected_count": inspection["rejected_files"],
                "failed_items": failed_items,
                "retryable": len(failed_items) > 0,
            }
    except HTTPException:
        db.rollback()
        for ref in all_created_cloud_refs:
            try:
                delete_object_pair(ref)
            except Exception:
                pass
        for dpath in all_created_disk_paths:
            try:
                dpath.unlink(missing_ok=True)
            except Exception:
                pass
        raise
    except Exception as exc:
        db.rollback()
        for ref in all_created_cloud_refs:
            try:
                delete_object_pair(ref)
            except Exception:
                pass
        for dpath in all_created_disk_paths:
            try:
                dpath.unlink(missing_ok=True)
            except Exception:
                pass
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Archive import failed cleanly with rollback: {exc}",
        )
