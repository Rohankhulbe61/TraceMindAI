"""Application settings and configuration for TraceMind AI."""

import os
from pathlib import Path
from typing import List, Set
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from pydantic import AliasChoices, Field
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
        populate_by_name=True,
    )

    maxmind_license_key: str = Field(default="", validation_alias="MAXMIND_LICENSE_KEY", repr=False)
    abuseipdb_api_key: str = Field(default="", validation_alias="ABUSEIPDB_API_KEY", repr=False)
    virustotal_api_key: str = Field(default="", validation_alias="VIRUSTOTAL_API_KEY", repr=False)
    ipinfo_token: str = Field(default="", validation_alias="IPINFO_TOKEN", repr=False)
    maptiler_api_key: str = Field(default="", validation_alias="MAPTILER_API_KEY", repr=False)
    ipdr_external_lookups_enabled: bool = Field(default=False, validation_alias="IPDR_EXTERNAL_LOOKUPS_ENABLED")
    geoip_city_db: str = "data/geoip/GeoLite2-City.mmdb"
    geoip_asn_db: str = "data/geoip/GeoLite2-ASN.mmdb"

    app_name: str = "TraceMind AI"
    env: str = "production" if IS_VERCEL else "development"
    db_url: str = _resolve_default_db_url()
    upload_dir: str = str(RUNTIME_WRITABLE_DIR / "uploads")
    image_ocr_enabled: bool = Field(default=False, validation_alias=AliasChoices("IMAGE_OCR_ENABLED", "TRACEMIND_IMAGE_OCR_ENABLED"))
    historical_case_linking_enabled: bool = Field(default=False, validation_alias=AliasChoices("HISTORICAL_CASE_LINKING_ENABLED", "TRACEMIND_HISTORICAL_CASE_LINKING_ENABLED"))
    ocr_languages: str = "eng"
    ocr_timeout_seconds: int = Field(default=30, ge=1, le=120)
    ocr_max_pixels: int = Field(default=16000000, ge=1000, le=40000000)
    max_file_size_mb: int = 50
    transcription_max_mb: int = Field(default=100, ge=1, le=500)
    transcription_max_seconds: int = Field(default=3600, ge=1, le=14400)
    transcription_model: str = "small"
    transcription_device: str = "cpu"
    transcription_compute_type: str = "int8"
    transcription_diarization_token: str = ""
    transcription_worker_enabled: bool = True
    # IPDR lead thresholds. Volumes are bytes, and ratios compare with the same subscriber.
    ipdr_upload_ratio: float = 8.0
    ipdr_min_session_upload_bytes: int = 50 * 1024 * 1024
    ipdr_min_daily_upload_bytes: int = 100 * 1024 * 1024
    ipdr_night_start_hour: int = 0
    ipdr_night_end_hour: int = 5
    ipdr_night_min_sessions: int = 3
    ipdr_night_min_bytes: int = 10 * 1024 * 1024
    ipdr_night_baseline_fraction: float = 0.1
    ipdr_rare_destination_max_subscribers: int = 3
    ipdr_rare_destination_min_bytes: int = 10 * 1024 * 1024
    ipdr_beacon_min_sessions: int = 5
    ipdr_beacon_min_bytes: int = 1024 * 1024
    ipdr_beacon_max_interval_cv: float = 0.15
    max_archive_compressed_mb: int = 50
    max_archive_uncompressed_mb: int = 100
    max_archive_file_count: int = 100
    max_archive_single_file_mb: int = 25
    max_archive_compression_ratio: float = 50.0
    archive_staged_ttl_seconds: int = 900
    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173,http://localhost:5174,http://127.0.0.1:5174"
    frontend_url: str = Field(
        default="",
        validation_alias=AliasChoices("TRACEMIND_FRONTEND_URL", "FRONTEND_URL"),
    )

    # Optional durable object storage (server-only env vars; never exposed to frontend)
    object_storage_provider: str = Field(
        default="auto",
        validation_alias=AliasChoices("TRACEMIND_OBJECT_STORAGE_PROVIDER", "OBJECT_STORAGE_PROVIDER"),
    )
    supabase_url: str = Field(
        default="",
        validation_alias=AliasChoices("SUPABASE_URL", "TRACEMIND_SUPABASE_URL"),
    )
    supabase_publishable_key: str = Field(
        default="",
        validation_alias=AliasChoices(
            "SUPABASE_PUBLISHABLE_KEY",
            "SUPABASE_ANON_KEY",
            "TRACEMIND_SUPABASE_PUBLISHABLE_KEY",
        ),
    )
    supabase_service_role_key: str = Field(
        default="",
        validation_alias=AliasChoices("SUPABASE_SERVICE_ROLE_KEY", "TRACEMIND_SUPABASE_SERVICE_ROLE_KEY"),
    )
    supabase_jwt_secret: str = Field(
        default="",
        validation_alias=AliasChoices("SUPABASE_JWT_SECRET", "TRACEMIND_SUPABASE_JWT_SECRET"),
    )
    supabase_jwks_url: str = Field(
        default="",
        validation_alias=AliasChoices("SUPABASE_JWKS_URL", "TRACEMIND_SUPABASE_JWKS_URL"),
    )
    supabase_storage_bucket: str = Field(
        default="tracemind-evidence",
        validation_alias=AliasChoices("SUPABASE_STORAGE_BUCKET", "TRACEMIND_SUPABASE_STORAGE_BUCKET"),
    )
    blob_read_write_token: str = Field(
        default="",
        validation_alias=AliasChoices("BLOB_READ_WRITE_TOKEN", "TRACEMIND_BLOB_READ_WRITE_TOKEN"),
    )

    # Authentication & Authorization
    allowed_user_ids: str = Field(
        default="",
        validation_alias=AliasChoices("TRACEMIND_ALLOWED_USER_IDS", "ALLOWED_USER_IDS"),
    )
    admin_cleanup_key: str = Field(
        default="",
        validation_alias=AliasChoices("TRACEMIND_ADMIN_CLEANUP_KEY", "ADMIN_CLEANUP_KEY"),
    )
    trust_proxy_headers: bool = Field(
        default=False,
        validation_alias=AliasChoices("TRACEMIND_TRUST_PROXY_HEADERS", "TRUST_PROXY_HEADERS"),
    )

    # Guest Mode Emergency Controls (server-side)
    guest_mode_enabled: bool = Field(
        default=True,
        validation_alias=AliasChoices("GUEST_MODE_ENABLED", "TRACEMIND_GUEST_MODE_ENABLED"),
    )
    guest_ml_enabled: bool = Field(
        default=True,
        validation_alias=AliasChoices("GUEST_ML_ENABLED", "TRACEMIND_GUEST_ML_ENABLED"),
    )
    guest_uploads_enabled: bool = Field(
        default=True,
        validation_alias=AliasChoices("GUEST_UPLOADS_ENABLED", "TRACEMIND_GUEST_UPLOADS_ENABLED"),
    )
    guest_reports_enabled: bool = Field(
        default=True,
        validation_alias=AliasChoices("GUEST_REPORTS_ENABLED", "TRACEMIND_GUEST_REPORTS_ENABLED"),
    )

    # Guest Resource Limits
    guest_max_investigations: int = Field(
        default=5,
        ge=1,
        validation_alias=AliasChoices("GUEST_MAX_INVESTIGATIONS", "TRACEMIND_GUEST_MAX_INVESTIGATIONS"),
    )
    guest_max_files_per_investigation: int = Field(
        default=20,
        ge=1,
        validation_alias=AliasChoices("GUEST_MAX_FILES_PER_INVESTIGATION", "TRACEMIND_GUEST_MAX_FILES_PER_INVESTIGATION"),
    )
    guest_max_file_size_mb: int = Field(
        default=10,
        ge=1,
        validation_alias=AliasChoices("GUEST_MAX_FILE_SIZE_MB", "TRACEMIND_GUEST_MAX_FILE_SIZE_MB"),
    )
    guest_max_total_storage_mb: int = Field(
        default=100,
        ge=1,
        validation_alias=AliasChoices("GUEST_MAX_TOTAL_STORAGE_MB", "TRACEMIND_GUEST_MAX_TOTAL_STORAGE_MB"),
    )
    guest_max_analyses_per_hour: int = Field(
        default=10,
        ge=1,
        validation_alias=AliasChoices("GUEST_MAX_ANALYSES_PER_HOUR", "TRACEMIND_GUEST_MAX_ANALYSES_PER_HOUR"),
    )
    guest_max_analyses_per_day: int = Field(
        default=25,
        ge=1,
        validation_alias=AliasChoices("GUEST_MAX_ANALYSES_PER_DAY", "TRACEMIND_GUEST_MAX_ANALYSES_PER_DAY"),
    )
    guest_max_concurrent_analyses: int = Field(
        default=1,
        ge=1,
        validation_alias=AliasChoices("GUEST_MAX_CONCURRENT_ANALYSES", "TRACEMIND_GUEST_MAX_CONCURRENT_ANALYSES"),
    )
    guest_max_reports_per_hour: int = Field(
        default=10,
        ge=1,
        validation_alias=AliasChoices("GUEST_MAX_REPORTS_PER_HOUR", "TRACEMIND_GUEST_MAX_REPORTS_PER_HOUR"),
    )
    guest_max_api_requests_per_minute: int = Field(
        default=120,
        ge=10,
        validation_alias=AliasChoices("GUEST_MAX_API_REQUESTS_PER_MINUTE", "TRACEMIND_GUEST_MAX_API_REQUESTS_PER_MINUTE"),
    )
    guest_max_records_per_analysis: int = Field(
        default=5000,
        ge=100,
        validation_alias=AliasChoices("GUEST_MAX_RECORDS_PER_ANALYSIS", "TRACEMIND_GUEST_MAX_RECORDS_PER_ANALYSIS"),
    )
    guest_max_archive_extracted_size_mb: int = Field(
        default=50,
        ge=1,
        validation_alias=AliasChoices("GUEST_MAX_ARCHIVE_EXTRACTED_SIZE_MB", "TRACEMIND_GUEST_MAX_ARCHIVE_EXTRACTED_SIZE_MB"),
    )
    guest_max_archive_files: int = Field(
        default=20,
        ge=1,
        validation_alias=AliasChoices("GUEST_MAX_ARCHIVE_FILES", "TRACEMIND_GUEST_MAX_ARCHIVE_FILES"),
    )
    guest_workspace_expiry_hours: int = Field(
        default=24,
        ge=1,
        validation_alias=AliasChoices("GUEST_WORKSPACE_EXPIRY_HOURS", "TRACEMIND_GUEST_WORKSPACE_EXPIRY_HOURS"),
    )

    # Authenticated Investigator Resource Limits
    investigator_max_files_per_investigation: int = Field(
        default=100,
        ge=1,
        validation_alias=AliasChoices(
            "INVESTIGATOR_MAX_FILES_PER_INVESTIGATION",
            "TRACEMIND_INVESTIGATOR_MAX_FILES_PER_INVESTIGATION",
        ),
    )
    investigator_max_file_size_mb: int = Field(
        default=50,
        ge=1,
        validation_alias=AliasChoices("INVESTIGATOR_MAX_FILE_SIZE_MB", "TRACEMIND_INVESTIGATOR_MAX_FILE_SIZE_MB"),
    )
    investigator_max_analyses_per_hour: int = Field(
        default=30,
        ge=1,
        validation_alias=AliasChoices("INVESTIGATOR_MAX_ANALYSES_PER_HOUR", "TRACEMIND_INVESTIGATOR_MAX_ANALYSES_PER_HOUR"),
    )
    investigator_max_analyses_per_day: int = Field(
        default=100,
        ge=1,
        validation_alias=AliasChoices("INVESTIGATOR_MAX_ANALYSES_PER_DAY", "TRACEMIND_INVESTIGATOR_MAX_ANALYSES_PER_DAY"),
    )
    investigator_max_concurrent_analyses: int = Field(
        default=1,
        ge=1,
        validation_alias=AliasChoices(
            "INVESTIGATOR_MAX_CONCURRENT_ANALYSES",
            "TRACEMIND_INVESTIGATOR_MAX_CONCURRENT_ANALYSES",
        ),
    )
    investigator_max_reports_per_hour: int = Field(
        default=30,
        ge=1,
        validation_alias=AliasChoices("INVESTIGATOR_MAX_REPORTS_PER_HOUR", "TRACEMIND_INVESTIGATOR_MAX_REPORTS_PER_HOUR"),
    )
    investigator_max_api_requests_per_minute: int = Field(
        default=300,
        ge=10,
        validation_alias=AliasChoices(
            "INVESTIGATOR_MAX_API_REQUESTS_PER_MINUTE",
            "TRACEMIND_INVESTIGATOR_MAX_API_REQUESTS_PER_MINUTE",
        ),
    )

    analysis_accepting_jobs: bool = True
    trusted_proxy_cidrs: str = ""
    global_guest_storage_mb: int = Field(default=1024, ge=1)
    global_guest_uploads_per_hour: int = Field(default=200, ge=1)
    global_guest_reports_per_hour: int = Field(default=50, ge=1)
    max_request_mb: int = Field(default=105, ge=1)
    allow_auth_user_deletion: bool = Field(
        default=False,
        validation_alias=AliasChoices("TRACEMIND_ALLOW_AUTH_USER_DELETION", "ALLOW_AUTH_USER_DELETION"),
    )
    workspace_operation_ttl_seconds: int = Field(
        default=300,
        ge=30,
        validation_alias=AliasChoices(
            "TRACEMIND_WORKSPACE_OPERATION_TTL_SECONDS",
            "WORKSPACE_OPERATION_TTL_SECONDS",
        ),
    )
    interactive_cache_ttl_seconds: int = Field(
        default=1800,
        ge=60,
        validation_alias=AliasChoices(
            "TRACEMIND_INTERACTIVE_CACHE_TTL_SECONDS",
            "INTERACTIVE_CACHE_TTL_SECONDS",
        ),
    )
    local_report_ttl_seconds: int = Field(
        default=3600,
        ge=60,
        validation_alias=AliasChoices(
            "TRACEMIND_LOCAL_REPORT_TTL_SECONDS",
            "LOCAL_REPORT_TTL_SECONDS",
        ),
    )
    local_evidence_cache_ttl_seconds: int = Field(
        default=3600,
        ge=60,
        validation_alias=AliasChoices(
            "TRACEMIND_LOCAL_EVIDENCE_CACHE_TTL_SECONDS",
            "LOCAL_EVIDENCE_CACHE_TTL_SECONDS",
        ),
    )

    # Global Azure Resource Protection
    global_max_concurrent_analyses: int = Field(
        default=1,
        ge=1,
        validation_alias=AliasChoices("GLOBAL_MAX_CONCURRENT_ANALYSES", "TRACEMIND_GLOBAL_MAX_CONCURRENT_ANALYSES"),
    )
    global_max_queued_analyses: int = Field(
        default=5,
        ge=1,
        validation_alias=AliasChoices("GLOBAL_MAX_QUEUED_ANALYSES", "TRACEMIND_GLOBAL_MAX_QUEUED_ANALYSES"),
    )
    global_guest_analyses_per_hour: int = Field(
        default=40,
        ge=1,
        validation_alias=AliasChoices("GLOBAL_GUEST_ANALYSES_PER_HOUR", "TRACEMIND_GLOBAL_GUEST_ANALYSES_PER_HOUR"),
    )
    global_guest_analyses_per_day: int = Field(
        default=150,
        ge=1,
        validation_alias=AliasChoices("GLOBAL_GUEST_ANALYSES_PER_DAY", "TRACEMIND_GLOBAL_GUEST_ANALYSES_PER_DAY"),
    )
    ip_rate_limit_per_minute: int = Field(
        default=600,
        ge=30,
        validation_alias=AliasChoices("IP_RATE_LIMIT_PER_MINUTE", "TRACEMIND_IP_RATE_LIMIT_PER_MINUTE"),
    )
    analysis_job_stale_seconds: int = Field(
        default=600,
        ge=60,
        validation_alias=AliasChoices("ANALYSIS_JOB_STALE_SECONDS", "TRACEMIND_ANALYSIS_JOB_STALE_SECONDS"),
    )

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
    def normalized_supabase_url(self) -> str:
        return (self.supabase_url or "").strip().rstrip("/")

    @property
    def effective_jwks_url(self) -> str:
        if (self.supabase_jwks_url or "").strip():
            return self.supabase_jwks_url.strip()
        base = self.normalized_supabase_url
        return f"{base}/auth/v1/.well-known/jwks.json" if base else ""

    @property
    def allowed_user_id_set(self) -> Set[str]:
        return {item.strip() for item in (self.allowed_user_ids or "").split(",") if item.strip()}

    @property
    def is_auth_configured(self) -> bool:
        return bool(self.normalized_supabase_url)

    @property
    def active_object_storage_backend(self) -> str:
        pref = (self.object_storage_provider or "auto").strip().lower()
        supa_url = self.normalized_supabase_url
        supa_key = (self.supabase_service_role_key or "").strip()
        blob_tok = (self.blob_read_write_token or "").strip()
        if pref == "supabase" or (pref == "auto" and supa_url and supa_key):
            return "supabase"
        if pref == "vercel_blob" or (pref == "auto" and blob_tok):
            return "vercel_blob"
        return "local"

    @property
    def is_durable_object_storage(self) -> bool:
        return self.active_object_storage_backend in {"supabase", "vercel_blob"}

    @property
    def cors_origin_list(self) -> List[str]:
        origins = [origin.strip() for origin in self.cors_origins.split(",") if origin.strip() and origin.strip() != "*"]
        if (self.frontend_url or "").strip():
            f_origin = self.frontend_url.strip().rstrip("/")
            if f_origin != "*" and f_origin not in origins:
                origins.append(f_origin)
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
