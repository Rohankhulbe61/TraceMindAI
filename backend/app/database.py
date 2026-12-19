"""Database engine, session management, declarative base, and lightweight column migration."""

import threading
from typing import Any, Dict
from urllib.parse import urlparse
from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import declarative_base, sessionmaker
from sqlalchemy.pool import NullPool
from app.config import IS_VERCEL, normalize_database_url, settings


def build_engine_kwargs(db_url: str, *, is_vercel: bool = IS_VERCEL) -> Dict[str, Any]:
    """Build SQLAlchemy engine kwargs compatible with both local SQLite and serverless PostgreSQL/PgBouncer."""
    norm_url = normalize_database_url(db_url)
    if norm_url.startswith("sqlite"):
        return {
            "connect_args": {"check_same_thread": False, "timeout": 30.0},
            "future": True,
        }

    # PostgreSQL / Supabase / PgBouncer transaction pooler configuration
    connect_args: Dict[str, Any] = {"prepare_threshold": None}
    parsed = urlparse(norm_url)
    host = (parsed.hostname or "").lower()
    if host not in {"localhost", "127.0.0.1", "::1"} and "sslmode=" not in norm_url.lower():
        connect_args["sslmode"] = "require"

    kwargs: Dict[str, Any] = {
        "connect_args": connect_args,
        "pool_pre_ping": True,
        "future": True,
    }
    if is_vercel:
        # Stateless serverless functions work cleanly with NullPool + external PgBouncer/Supabase pooler
        kwargs["poolclass"] = NullPool
    else:
        kwargs["pool_size"] = 5
        kwargs["max_overflow"] = 5
        kwargs["pool_recycle"] = 300
    return kwargs


_EFFECTIVE_DB_URL = normalize_database_url(settings.db_url)
engine = create_engine(
    _EFFECTIVE_DB_URL,
    **build_engine_kwargs(_EFFECTIVE_DB_URL),
)

# Serializes heavy multi-step write pipelines (e.g. AI analysis + readiness writes)
# inside the process so concurrent requests do not collide on SQLite locks.
db_write_lock = threading.RLock()

if _EFFECTIVE_DB_URL.startswith("sqlite"):
    @event.listens_for(engine, "connect")
    def _set_sqlite_pragma(dbapi_connection, connection_record):
        cursor = dbapi_connection.cursor()
        try:
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.execute("PRAGMA busy_timeout=30000")
            if ":memory:" not in _EFFECTIVE_DB_URL:
                try:
                    cursor.execute("PRAGMA journal_mode=WAL")
                    cursor.execute("PRAGMA synchronous=NORMAL")
                except Exception:
                    pass
        finally:
            cursor.close()

SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine, future=True)

Base = declarative_base()

_INIT_LOCK = threading.Lock()
_INITIALIZED_URLS: set[str] = set()


def ensure_runtime_initialized(target_engine=engine) -> None:
    """Idempotently create tables, apply migrations, and prepare writable runtime dirs."""
    db_key = str(target_engine.url)
    if db_key in _INITIALIZED_URLS:
        return
    with _INIT_LOCK:
        if db_key in _INITIALIZED_URLS:
            return
        # Ensure all ORM models are registered and writable directories exist BEFORE opening SQLite
        import app.models.entities  # noqa: F401
        from pathlib import Path

        if str(target_engine.url).startswith("sqlite") and target_engine.url.database and target_engine.url.database != ":memory:":
            Path(target_engine.url.database).parent.mkdir(parents=True, exist_ok=True)
        settings.originals_dir.mkdir(parents=True, exist_ok=True)
        settings.working_dir.mkdir(parents=True, exist_ok=True)
        settings.reports_dir.mkdir(parents=True, exist_ok=True)

        Base.metadata.create_all(bind=target_engine)
        ensure_schema_migrations(target_engine)
        _INITIALIZED_URLS.add(db_key)


def get_postgres_migration_statements() -> list[str]:
    """Return idempotent PostgreSQL DDL migration statements for upgrading existing schemas."""
    return [
        "ALTER TABLE investigations ADD COLUMN IF NOT EXISTS owner_uid VARCHAR(128) NOT NULL DEFAULT 'local-default'",
        "ALTER TABLE user_profiles ADD COLUMN IF NOT EXISTS account_type VARCHAR(32) NOT NULL DEFAULT 'investigator'",
        "ALTER TABLE evidence_files ADD COLUMN IF NOT EXISTS owner_uid VARCHAR(128) NOT NULL DEFAULT 'local-default'",
        "ALTER TABLE evidence_files ADD COLUMN IF NOT EXISTS storage_mode VARCHAR(16) NOT NULL DEFAULT 'LOCAL'",
        "ALTER TABLE evidence_files ADD COLUMN IF NOT EXISTS cloud_storage_path VARCHAR(512)",
        "ALTER TABLE evidence_files ADD COLUMN IF NOT EXISTS is_archive_container BOOLEAN NOT NULL DEFAULT FALSE",
        "ALTER TABLE evidence_files ADD COLUMN IF NOT EXISTS parent_archive_id VARCHAR(64)",
        "ALTER TABLE evidence_files ADD COLUMN IF NOT EXISTS parent_archive_sha256 VARCHAR(64)",
        "ALTER TABLE evidence_files ADD COLUMN IF NOT EXISTS archive_relative_path VARCHAR(512)",
        "ALTER TABLE evidence_files ADD COLUMN IF NOT EXISTS extracted_at TIMESTAMPTZ",
        "CREATE INDEX IF NOT EXISTS ix_evidence_records_inv_ev_idx ON evidence_records (investigation_id, evidence_id, record_index)",
        "CREATE INDEX IF NOT EXISTS ix_timeline_events_inv_status ON timeline_events (investigation_id, timestamp_status)",
        "CREATE INDEX IF NOT EXISTS ix_ecve_findings_inv_level_status ON ecve_findings (investigation_id, ecve_level, review_status)",
        "CREATE INDEX IF NOT EXISTS ix_entity_candidates_inv_status ON entity_resolution_candidates (investigation_id, verification_status)",
        "CREATE INDEX IF NOT EXISTS ix_evidence_gaps_inv_cat_status ON evidence_gaps (investigation_id, gap_category, resolution_status)",
        "CREATE INDEX IF NOT EXISTS ix_quota_res_owner_res_created ON quota_reservations (owner_uid, resource_type, created_at)",
        "CREATE INDEX IF NOT EXISTS ix_quota_res_type_res_created ON quota_reservations (account_type, resource_type, created_at)",
        "CREATE INDEX IF NOT EXISTS ix_analysis_jobs_inv_status ON analysis_jobs (investigation_id, status)",
        "CREATE INDEX IF NOT EXISTS ix_analysis_jobs_owner_status ON analysis_jobs (owner_uid, status)",
        "CREATE INDEX IF NOT EXISTS ix_workspace_ops_owner_expires ON workspace_operations (owner_uid, expires_at)",
        "CREATE INDEX IF NOT EXISTS ix_workspace_ops_inv_expires ON workspace_operations (investigation_id, expires_at)",
        "CREATE UNIQUE INDEX IF NOT EXISTS ix_interactive_cache_lookup ON interactive_caches (owner_uid, investigation_id, cache_key)",
    ]


def ensure_schema_migrations(target_engine=engine) -> None:
    """Add newly introduced columns to existing SQLite or PostgreSQL tables without destroying data."""
    url_str = str(target_engine.url)
    if url_str.startswith("postgresql"):
        Base.metadata.create_all(bind=target_engine)
        with target_engine.begin() as conn:
            for stmt in get_postgres_migration_statements():
                conn.execute(text(stmt))
        return

    if not url_str.startswith("sqlite"):
        return
    with target_engine.begin() as conn:
        prof_cols = {row[1] for row in conn.execute(text("PRAGMA table_info(user_profiles)")).fetchall()}
        if prof_cols and "account_type" not in prof_cols:
            conn.execute(text("ALTER TABLE user_profiles ADD COLUMN account_type VARCHAR(32) NOT NULL DEFAULT 'investigator'"))

        inv_cols = {row[1] for row in conn.execute(text("PRAGMA table_info(investigations)")).fetchall()}
        if inv_cols and "owner_uid" not in inv_cols:
            conn.execute(text("ALTER TABLE investigations ADD COLUMN owner_uid VARCHAR(128) NOT NULL DEFAULT 'local-default'"))

        ev_cols = {row[1] for row in conn.execute(text("PRAGMA table_info(evidence_files)")).fetchall()}
        if ev_cols and "owner_uid" not in ev_cols:
            conn.execute(text("ALTER TABLE evidence_files ADD COLUMN owner_uid VARCHAR(128) NOT NULL DEFAULT 'local-default'"))
        if ev_cols and "storage_mode" not in ev_cols:
            conn.execute(text("ALTER TABLE evidence_files ADD COLUMN storage_mode VARCHAR(16) NOT NULL DEFAULT 'LOCAL'"))
        if ev_cols and "cloud_storage_path" not in ev_cols:
            conn.execute(text("ALTER TABLE evidence_files ADD COLUMN cloud_storage_path VARCHAR(512)"))
        if ev_cols and "is_archive_container" not in ev_cols:
            conn.execute(text("ALTER TABLE evidence_files ADD COLUMN is_archive_container BOOLEAN NOT NULL DEFAULT 0"))
        if ev_cols and "parent_archive_id" not in ev_cols:
            conn.execute(text("ALTER TABLE evidence_files ADD COLUMN parent_archive_id VARCHAR(64)"))
        if ev_cols and "parent_archive_sha256" not in ev_cols:
            conn.execute(text("ALTER TABLE evidence_files ADD COLUMN parent_archive_sha256 VARCHAR(64)"))
        if ev_cols and "archive_relative_path" not in ev_cols:
            conn.execute(text("ALTER TABLE evidence_files ADD COLUMN archive_relative_path VARCHAR(512)"))
        if ev_cols and "extracted_at" not in ev_cols:
            conn.execute(text("ALTER TABLE evidence_files ADD COLUMN extracted_at DATETIME"))

        # Ensure any newly added ORM tables and indexes are also created when migrations run directly
        Base.metadata.create_all(bind=target_engine)
        for stmt in get_postgres_migration_statements():
            if stmt.startswith("CREATE INDEX IF NOT EXISTS"):
                conn.execute(text(stmt))


def get_db():
    """FastAPI dependency yielding a scoped SQLAlchemy session."""
    ensure_runtime_initialized(engine)
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
