"""Application settings and configuration for TraceMind AI."""

import os
from pathlib import Path
from typing import List
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from pydantic_settings import BaseSettings, SettingsConfigDict


BASE_DIR = Path(__file__).resolve().parent.parent
IS_VERCEL = bool(os.environ.get("VERCEL"))
RUNTIME_WRITABLE_DIR = Path("/tmp/tracemind") if IS_VERCEL else BASE_DIR


_NON_LIBPQ_QUERY_PARAMS = {"pgbouncer", "connection_limit"}


def normalize_database_url(raw_url: str) -> str:
    """Normalize postgres URLs to SQLAlchemy psycopg3 driver URLs safe for Supabase Pooler."""
    raw = (raw_url or "").strip()
    if raw.startswith("postgres://"):
        raw = "postgresql+psycopg://" + raw[len("postgres://") :]
    elif raw.startswith("postgresql://"):
        raw = "postgresql+psycopg://" + raw[len("postgresql://") :]
    elif raw.startswith("postgresql+psycopg2://"):
        raw = "postgresql+psycopg://" + raw[len("postgresql+psycopg2://") :]

    if raw.startswith("postgresql+psycopg://") and "?" in raw:
        parts = urlsplit(raw)
        pairs = parse_qsl(parts.query, keep_blank_values=True)
        filtered = [(k, v) for k, v in pairs if k.lower() not in _NON_LIBPQ_QUERY_PARAMS]
        if len(filtered) != len(pairs):
            raw = urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(filtered), parts.fragment))
    return raw


def _resolve_default_db_url() -> str:
    for env_key in ("TRACEMIND_DB_URL", "DATABASE_URL", "POSTGRES_URL", "POSTGRES_PRISMA_URL"):
        raw = os.environ.get(env_key, "").strip()
        if raw:
            return normalize_database_url(raw)
    return f"sqlite:///{(RUNTIME_WRITABLE_DIR / 'tracemind.db').as_posix()}"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="TRACEMIND_",
        env_file=str(BASE_DIR / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "TraceMind AI"
    env: str = "production" if IS_VERCEL else "development"
    db_url: str = _resolve_default_db_url()
    upload_dir: str = str(RUNTIME_WRITABLE_DIR / "uploads")
    max_file_size_mb: int = 25
    max_archive_compressed_mb: int = 50
    max_archive_uncompressed_mb: int = 100
    max_archive_file_count: int = 100
    max_archive_single_file_mb: int = 25
    max_archive_compression_ratio: float = 50.0
    archive_staged_ttl_seconds: int = 900
    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173,http://localhost:5174,http://127.0.0.1:5174"

    # Optional durable object storage (server-only env vars; never exposed to frontend)
    object_storage_provider: str = os.environ.get("TRACEMIND_OBJECT_STORAGE_PROVIDER", "auto")
    supabase_url: str = os.environ.get("SUPABASE_URL", "").strip().rstrip("/")
    supabase_service_role_key: str = os.environ.get("SUPABASE_SERVICE_ROLE_KEY", "").strip()
    supabase_storage_bucket: str = os.environ.get("SUPABASE_STORAGE_BUCKET", "tracemind-evidence").strip() or "tracemind-evidence"
    blob_read_write_token: str = os.environ.get("BLOB_READ_WRITE_TOKEN", "").strip()

    # AI & Correlation defaults
    performance_metrics: bool = False
    embedding_model: str = "all-MiniLM-L6-v2"
    spacy_model: str = "en_core_web_sm"
    weight_semantic: float = 0.45
    weight_entity: float = 0.35
    weight_temporal: float = 0.20
    correlation_threshold: float = 0.38

    @property
    def is_postgres(self) -> bool:
        return normalize_database_url(self.db_url).startswith("postgresql")

    @property
    def active_object_storage_backend(self) -> str:
        pref = (self.object_storage_provider or "auto").strip().lower()
        if pref == "supabase" or (pref == "auto" and self.supabase_url and self.supabase_service_role_key):
            return "supabase"
        if pref == "vercel_blob" or (pref == "auto" and self.blob_read_write_token):
            return "vercel_blob"
        return "local"

    @property
    def is_durable_object_storage(self) -> bool:
        return self.active_object_storage_backend in {"supabase", "vercel_blob"}

    @property
    def cors_origin_list(self) -> List[str]:
        origins = [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]
        for env_key in ("VERCEL_URL", "VERCEL_BRANCH_URL", "VERCEL_PROJECT_PRODUCTION_URL"):
            host = os.environ.get(env_key, "").strip()
            if host:
                origin = host if host.startswith("http") else f"https://{host}"
                if origin not in origins:
                    origins.append(origin)
        return origins

    @property
    def max_file_size_bytes(self) -> int:
        return self.max_file_size_mb * 1024 * 1024

    @property
    def max_archive_compressed_bytes(self) -> int:
        return self.max_archive_compressed_mb * 1024 * 1024

    @property
    def max_archive_uncompressed_bytes(self) -> int:
        return self.max_archive_uncompressed_mb * 1024 * 1024

    @property
    def max_archive_single_file_bytes(self) -> int:
        return self.max_archive_single_file_mb * 1024 * 1024

    @property
    def archive_staging_dir(self) -> Path:
        return Path(self.upload_dir) / "archive_staging"

    @property
    def originals_dir(self) -> Path:
        return Path(self.upload_dir) / "originals"

    @property
    def working_dir(self) -> Path:
        return Path(self.upload_dir) / "working"

    @property
    def reports_dir(self) -> Path:
        return RUNTIME_WRITABLE_DIR / "reports_output"


settings = Settings()
