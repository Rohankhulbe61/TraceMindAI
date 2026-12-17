"""Safe production persistence verification script (PostgreSQL + private Supabase Storage).

Strict security rules:
  - Never prints DATABASE_URL, credentials, project refs, service keys, or tokens.
  - Never writes or deletes production records in PostgreSQL (runs DDL/migration check inside
    a temporary isolated schema and drops that temporary schema in finally).
  - Uploads only a synthetic healthcheck object under `healthcheck/`, verifies SHA-256 roundtrip,
    and deletes it cleanly.
"""

import argparse
from pathlib import Path
import sys
import uuid
from urllib.parse import urlparse

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from sqlalchemy import create_engine, text  # noqa: E402

from app.config import normalize_database_url, settings  # noqa: E402
from app.database import Base, build_engine_kwargs, get_postgres_migration_statements  # noqa: E402
from app.services.integrity_service import compute_sha256_bytes  # noqa: E402
from app.services.storage_service import (  # noqa: E402
    build_object_key,
    delete_object_pair,
    fetch_object_bytes,
    inspect_supabase_bucket,
    store_object_bytes,
)


def _describe_db_safely(raw_url: str) -> dict:
    norm = normalize_database_url(raw_url)
    parsed = urlparse(norm)
    port = parsed.port
    is_pg = norm.startswith("postgresql")
    return {
        "backend": "postgresql" if is_pg else "sqlite",
        "driver": parsed.scheme,
        "port": port,
        "pooler_mode": "transaction_pooler" if port == 6543 else ("session_or_direct" if is_pg else "local_file"),
        "credentials_redacted": True,
    }


def verify_postgres_isolated(raw_url: str) -> dict:
    norm = normalize_database_url(raw_url)
    if not norm.startswith("postgresql"):
        return {"ok": False, "reason": "DATABASE_URL / TRACEMIND_DB_URL is not configured for PostgreSQL."}

    try:
        import psycopg  # noqa: F401
    except ModuleNotFoundError:
        return {"ok": False, "reason": "psycopg package is not installed in the active Python environment."}

    import app.models.entities  # noqa: F401

    engine_kwargs = build_engine_kwargs(norm, is_vercel=True)
    test_engine = create_engine(norm, **engine_kwargs)
    isolated_schema = f"tracemind_verify_{uuid.uuid4().hex[:10]}"

    try:
        with test_engine.begin() as conn:
            conn.execute(text("SELECT 1"))
            version = conn.execute(text("SHOW server_version")).scalar_one()

        # Run DDL & idempotent ALTER checks strictly inside a disposable isolated schema
        with test_engine.begin() as conn:
            conn.execute(text(f'CREATE SCHEMA "{isolated_schema}"'))
        try:
            schema_metadata = Base.metadata
            # Use schema_translate_map so ORM tables compile cleanly into the temporary schema
            with test_engine.begin() as conn:
                conn = conn.execution_options(schema_translate_map={None: isolated_schema})
                conn.execute(text(f'SET LOCAL search_path TO "{isolated_schema}"'))
                schema_metadata.create_all(bind=conn)
                for stmt in get_postgres_migration_statements():
                    conn.execute(text(stmt))
                rows = conn.execute(
                    text(
                        "SELECT table_name FROM information_schema.tables "
                        "WHERE table_schema = :schema ORDER BY table_name"
                    ),
                    {"schema": isolated_schema},
                ).fetchall()
                created_tables = [r[0] for r in rows]
        finally:
            with test_engine.begin() as conn:
                conn.execute(text(f'DROP SCHEMA IF EXISTS "{isolated_schema}" CASCADE'))

        return {
            "ok": True,
            "server_version": str(version),
            "engine_pool": engine_kwargs["poolclass"].__name__,
            "prepare_threshold": engine_kwargs["connect_args"].get("prepare_threshold"),
            "sslmode": engine_kwargs["connect_args"].get("sslmode", "default"),
            "isolated_schema_tables_verified": len(created_tables),
            "production_data_modified": False,
        }
    finally:
        test_engine.dispose()


def verify_supabase_storage_roundtrip() -> dict:
    if not (settings.supabase_url and settings.supabase_service_role_key):
        return {
            "ok": False,
            "reason": "SUPABASE_URL or SUPABASE_SERVICE_ROLE_KEY is not configured in environment.",
        }

    key_kind = "sb_secret" if settings.supabase_service_role_key.startswith("sb_secret_") else "legacy_or_jwt"
    bucket_info = inspect_supabase_bucket(settings.supabase_storage_bucket)
    if not bucket_info.get("exists"):
        return {
            "ok": False,
            "bucket": bucket_info.get("bucket"),
            "key_kind": key_kind,
            "reason": f"Bucket '{bucket_info.get('bucket')}' does not exist or could not be read.",
        }
    if not bucket_info.get("private"):
        return {
            "ok": False,
            "bucket": bucket_info.get("bucket"),
            "key_kind": key_kind,
            "reason": f"Bucket '{bucket_info.get('bucket')}' is NOT private (public=true).",
        }

    synthetic_payload = f"TraceMind AI storage verification {uuid.uuid4().hex}\n".encode("utf-8")
    expected_sha256 = compute_sha256_bytes(synthetic_payload)
    key = build_object_key("healthcheck", "verify", f"probe_{uuid.uuid4().hex[:12]}.txt")

    backend_name, storage_ref = store_object_bytes(key, synthetic_payload, "text/plain")
    downloaded = fetch_object_bytes(storage_ref)
    actual_sha256 = compute_sha256_bytes(downloaded) if downloaded is not None else None
    delete_object_pair(storage_ref)
    after_delete = fetch_object_bytes(storage_ref)

    roundtrip_ok = bool(
        backend_name == "supabase"
        and storage_ref
        and downloaded == synthetic_payload
        and actual_sha256 == expected_sha256
        and after_delete is None
    )

    return {
        "ok": roundtrip_ok,
        "bucket": bucket_info.get("bucket"),
        "bucket_private": True,
        "key_kind": key_kind,
        "upload_ok": bool(storage_ref),
        "sha256_match": actual_sha256 == expected_sha256,
        "deleted_cleanly": after_delete is None,
    }


def main() -> int:
    import json

    parser = argparse.ArgumentParser(description="Safely verify TraceMind AI PostgreSQL & Supabase Storage.")
    parser.add_argument("--skip-db", action="store_true", help="Skip live PostgreSQL connectivity/schema check.")
    parser.add_argument("--skip-storage", action="store_true", help="Skip live Supabase Storage check.")
    args = parser.parse_args()

    report = {"database_config": _describe_db_safely(settings.db_url)}
    all_ok = True

    if not args.skip_db:
        db_res = verify_postgres_isolated(settings.db_url)
        report["postgres_check"] = db_res
        if not db_res.get("ok"):
            all_ok = False

    if not args.skip_storage:
        st_res = verify_supabase_storage_roundtrip()
        report["supabase_storage_check"] = st_res
        if not st_res.get("ok"):
            all_ok = False

    print(json.dumps(report, indent=2))
    return 0 if all_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
