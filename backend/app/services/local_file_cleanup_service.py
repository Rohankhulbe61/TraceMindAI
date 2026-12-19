"""Replica-local temporary file and ephemeral evidence cache cleanup.

On Azure Container Apps, each replica has its own ephemeral filesystem. A scheduled
Container Apps Job cleans durable cloud storage and database records, but cannot see
another replica's local disk. This service runs safely inside each API replica's
background poll loop to reclaim disk space without ever deleting:
- files belonging to active jobs or in-flight WorkspaceOperations
- local evidence copies that lack a durable cloud_storage_path backup
- archive staging directories whose session is still AUTHORIZED/PREVIEWED and unexpired
- any path outside configured runtime directories
"""

from datetime import datetime, timezone
import logging
from pathlib import Path
import shutil
import time
from typing import Any, Dict, Set

from sqlalchemy.orm import Session, sessionmaker

from app.config import settings
from app.models.entities import AnalysisJob, ArchiveStagingSession, EvidenceFile, WorkspaceOperation
from app.services.storage_service import sanitize_owner_segment

logger = logging.getLogger(__name__)


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _as_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _active_investigation_ids(db: Session, now: datetime) -> Set[str]:
    active_jobs = {
        row[0]
        for row in db.query(AnalysisJob.investigation_id)
        .filter(AnalysisJob.status.in_(["QUEUED", "RUNNING"]))
        .all()
        if row[0]
    }
    active_ops = {
        row[0]
        for row in db.query(WorkspaceOperation.investigation_id)
        .filter(WorkspaceOperation.expires_at > now)
        .all()
        if row[0]
    }
    return active_jobs | active_ops


def _has_active_report_op(db: Session, now: datetime) -> bool:
    return (
        db.query(WorkspaceOperation.id)
        .filter(WorkspaceOperation.op_type == "REPORT", WorkspaceOperation.expires_at > now)
        .first()
        is not None
    )


def sweep_replica_local_files(db: Session) -> Dict[str, Any]:
    """Safely prune stale replica-local staging dirs, old PDFs, and cloud-backed cached files."""
    now = _utcnow()
    now_ts = time.time()
    stats = {
        "staging_dirs_removed": 0,
        "reports_removed": 0,
        "cached_evidence_files_removed": 0,
        "errors": 0,
    }

    active_invs = _active_investigation_ids(db, now)

    # 1. Clean expired local archive staging directories (never touch active/unexpired sessions)
    staging_root = settings.archive_staging_dir.resolve()
    if staging_root.exists():
        ttl = max(60, int(settings.archive_staged_ttl_seconds))
        active_stage_dirs: Set[Path] = set()
        for sess in (
            db.query(ArchiveStagingSession)
            .filter(
                ArchiveStagingSession.local_stage_dir.isnot(None),
                ArchiveStagingSession.status.in_(["AUTHORIZED", "PREVIEWED"]),
            )
            .all()
        ):
            exp = _as_utc(sess.expires_at)
            if (exp is not None and exp > now) or sess.investigation_id in active_invs:
                try:
                    active_stage_dirs.add(Path(sess.local_stage_dir).resolve())
                except Exception:
                    pass

        for owner_dir in list(staging_root.iterdir()):
            if not owner_dir.is_dir():
                continue
            try:
                resolved_owner = owner_dir.resolve()
                if not resolved_owner.is_relative_to(staging_root):
                    continue
                for stage_dir in list(resolved_owner.iterdir()):
                    if not stage_dir.is_dir():
                        continue
                    resolved_stage = stage_dir.resolve()
                    if not resolved_stage.is_relative_to(staging_root):
                        continue
                    if resolved_stage in active_stage_dirs:
                        continue
                    age = now_ts - resolved_stage.stat().st_mtime
                    if age > ttl:
                        shutil.rmtree(resolved_stage, ignore_errors=False)
                        stats["staging_dirs_removed"] += 1
                # Remove empty owner directory cleanly
                if resolved_owner.exists() and not any(resolved_owner.iterdir()):
                    resolved_owner.rmdir()
            except Exception:
                stats["errors"] += 1

    # 2. Clean old generated PDF reports in reports_output/ (skip if any REPORT op is active)
    reports_root = settings.reports_dir.resolve()
    if reports_root.exists() and not _has_active_report_op(db, now):
        report_ttl = max(60, int(settings.local_report_ttl_seconds))
        for pdf_path in list(reports_root.glob("TraceMind_Report_*.pdf")):
            try:
                resolved = pdf_path.resolve()
                if not resolved.is_relative_to(reports_root) or not resolved.is_file():
                    continue
                if (now_ts - resolved.stat().st_mtime) > report_ttl:
                    resolved.unlink(missing_ok=True)
                    stats["reports_removed"] += 1
            except Exception:
                stats["errors"] += 1

    # 3. Prune ephemeral local copies of evidence ONLY when durably stored in cloud storage
    if settings.is_durable_object_storage:
        ev_ttl = max(60, int(settings.local_evidence_cache_ttl_seconds))
        originals_root = settings.originals_dir.resolve()
        working_root = settings.working_dir.resolve()
        candidates = (
            db.query(EvidenceFile)
            .filter(
                EvidenceFile.cloud_storage_path.isnot(None),
                EvidenceFile.processing_status.in_(["PROCESSED", "CONTAINER", "FAILED"]),
            )
            .all()
        )
        for ev in candidates:
            if ev.investigation_id in active_invs:
                continue
            owner_seg = sanitize_owner_segment(ev.owner_uid)
            for raw_path, root in ((ev.original_path, originals_root), (ev.working_path, working_root)):
                if not raw_path:
                    continue
                try:
                    p = Path(raw_path).resolve()
                    allowed_owner_root = root / owner_seg
                    if not p.is_relative_to(allowed_owner_root):
                        continue
                    if p.exists() and p.is_file() and (now_ts - p.stat().st_mtime) > ev_ttl:
                        p.unlink(missing_ok=True)
                        stats["cached_evidence_files_removed"] += 1
                except Exception:
                    stats["errors"] += 1

    if any(v > 0 for k, v in stats.items() if k != "errors"):
        logger.info("Replica-local cleanup swept: %s", stats)
    return stats


def sweep_replica_local_files_safe(factory: sessionmaker) -> None:
    """Wrapper for background poll loops that never propagates cleanup errors."""
    try:
        with factory() as db:
            # Also purge expired WorkspaceOperation leases cleanly
            db.query(WorkspaceOperation).filter(WorkspaceOperation.expires_at < _utcnow()).delete(
                synchronize_session=False
            )
            db.commit()
            sweep_replica_local_files(db)
    except Exception:
        logger.exception("Replica-local file cleanup failed")
