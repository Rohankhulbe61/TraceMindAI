"""Production persistence, PostgreSQL compatibility, and durable object storage tests."""

from datetime import datetime, timezone
from io import BytesIO
import json
from pathlib import Path
import shutil
from typing import Dict
from urllib import error as url_error
from urllib import parse as url_parse

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.dialects import postgresql
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import NullPool
from sqlalchemy.schema import CreateTable

from app.config import normalize_database_url, settings
from app.database import Base, build_engine_kwargs, get_db, get_postgres_migration_statements
from app.models.entities import EvidenceFile, EvidenceRecord
from app.services import consistency_service, correlation_service, storage_service, timeline_service
from app.services.analysis_orchestrator import get_effective_config
from app.services.verification_service import build_ecve_findings


class _MockHTTPResponse:
    def __init__(self, status: int = 200, body: bytes = b""):
        self.status = status
        self._body = body

    def read(self) -> bytes:
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


def _install_mock_cloud_storage(monkeypatch, expected_supabase_key: str = "mock-service-role-key"):
    """Simulate authenticated private Supabase Storage & Vercel Blob HTTP APIs in memory."""
    buckets: Dict[str, dict] = {}
    objects: Dict[str, bytes] = {}
    blobs: Dict[str, bytes] = {}
    signed_tokens: Dict[str, str] = {}
    storage_service._SUPABASE_BUCKET_VERIFIED.clear()

    def fake_urlopen(req, timeout=10):
        url = req.full_url
        method = req.get_method()
        headers = {k.lower(): v for k, v in req.header_items()}

        # Simulated Supabase Storage REST API
        if url.startswith("https://mock-proj.supabase.co/storage/v1/"):
            # Signed PUT upload by browser uses token query param WITHOUT service-role apikey/authorization headers
            if "/storage/v1/object/upload/sign/" in url and method == "PUT":
                assert "apikey" not in headers and "authorization" not in headers
                parsed = url_parse.urlsplit(url)
                rel = url_parse.unquote(parsed.path.split("/storage/v1/object/upload/sign/", 1)[1])
                qs = url_parse.parse_qs(parsed.query)
                tok = (qs.get("token") or [""])[0]
                if not tok or signed_tokens.get(tok) != rel:
                    raise url_error.HTTPError(url, 403, "Forbidden", {}, BytesIO(b""))
                if rel in objects:
                    raise url_error.HTTPError(url, 409, "Conflict: cannot overwrite existing object", {}, BytesIO(b""))
                objects[rel] = bytes(req.data or b"")
                return _MockHTTPResponse(200, json.dumps({"Key": rel}).encode("utf-8"))

            assert headers.get("apikey") == expected_supabase_key
            if expected_supabase_key.startswith("sb_secret_"):
                assert "authorization" not in headers
            else:
                assert headers.get("authorization") == f"Bearer {expected_supabase_key}"

            if "/storage/v1/object/upload/sign/" in url and method == "POST":
                rel = url_parse.unquote(url.split("/storage/v1/object/upload/sign/", 1)[1])
                tok = f"sig_{len(signed_tokens) + 1}_{abs(hash(rel)) % 100000}"
                signed_tokens[tok] = rel
                signed_rel = f"/object/upload/sign/{url_parse.quote(rel, safe='/')}?token={tok}"
                return _MockHTTPResponse(200, json.dumps({"url": signed_rel}).encode("utf-8"))

            if url.startswith("https://mock-proj.supabase.co/storage/v1/bucket"):
                if method == "GET":
                    bname = url.rsplit("/", 1)[-1]
                    if bname not in buckets:
                        raise url_error.HTTPError(url, 404, "Not Found", {}, BytesIO(b""))
                    return _MockHTTPResponse(200, json.dumps(buckets[bname]).encode("utf-8"))
                if method == "POST":
                    payload = json.loads((req.data or b"{}").decode("utf-8"))
                    assert payload.get("public") is False
                    buckets[payload["id"]] = payload
                    return _MockHTTPResponse(200, json.dumps(payload).encode("utf-8"))

            if "/storage/v1/object/authenticated/" in url:
                rel = url.split("/storage/v1/object/authenticated/", 1)[1]
                rel = url_parse.unquote(rel)
                if rel not in objects:
                    raise url_error.HTTPError(url, 404, "Not Found", {}, BytesIO(b""))
                return _MockHTTPResponse(200, objects[rel])

            if "/storage/v1/object/" in url:
                rel = url_parse.unquote(url.split("/storage/v1/object/", 1)[1])
                if method == "POST":
                    objects[rel] = bytes(req.data or b"")
                    return _MockHTTPResponse(200, json.dumps({"Key": rel}).encode("utf-8"))
                if method == "DELETE":
                    objects.pop(rel, None)
                    return _MockHTTPResponse(200, b"{}")

        # Simulated Vercel Blob REST API
        if url.startswith("https://blob.vercel-storage.com/"):
            assert headers.get("authorization") == "Bearer mock-blob-token"
            if url == "https://blob.vercel-storage.com/delete" and method == "POST":
                payload = json.loads((req.data or b"{}").decode("utf-8"))
                for target_url in payload.get("urls", []):
                    blobs.pop(target_url, None)
                return _MockHTTPResponse(200, b"{}")
            if method == "PUT":
                blobs[url] = bytes(req.data or b"")
                return _MockHTTPResponse(200, json.dumps({"url": url}).encode("utf-8"))
            if method == "GET":
                if url not in blobs:
                    raise url_error.HTTPError(url, 404, "Not Found", {}, BytesIO(b""))
                return _MockHTTPResponse(200, blobs[url])

        raise AssertionError(f"Unexpected external HTTP request in test: {method} {url}")

    monkeypatch.setattr(storage_service.url_request, "urlopen", fake_urlopen)
    return buckets, objects, blobs


def test_postgres_url_normalization_and_engine_kwargs():
    assert normalize_database_url("postgres://u:p@db.example.com:5432/app") == (
        "postgresql+psycopg://u:p@db.example.com:5432/app"
    )
    assert normalize_database_url("postgresql://u:p@db.example.com:5432/app") == (
        "postgresql+psycopg://u:p@db.example.com:5432/app"
    )
    assert normalize_database_url("postgresql+psycopg://u:p@db.example.com:5432/app") == (
        "postgresql+psycopg://u:p@db.example.com:5432/app"
    )
    assert normalize_database_url("postgresql+psycopg2://u:p@db.example.com:5432/app") == (
        "postgresql+psycopg://u:p@db.example.com:5432/app"
    )
    assert (
        normalize_database_url(
            "postgres://u:p@aws-0-ap-south-1.pooler.supabase.com:6543/postgres?pgbouncer=true&sslmode=require&connection_limit=1"
        )
        == "postgresql+psycopg://u:p@aws-0-ap-south-1.pooler.supabase.com:6543/postgres?sslmode=require"
    )
    assert normalize_database_url("sqlite:///./tracemind.db") == "sqlite:///./tracemind.db"

    pg_serverless_kwargs = build_engine_kwargs(
        "postgres://u:p@aws-0-ap-south-1.pooler.supabase.com:6543/postgres",
        is_vercel=True,
    )
    assert pg_serverless_kwargs["poolclass"] is NullPool
    assert pg_serverless_kwargs["pool_pre_ping"] is True
    assert pg_serverless_kwargs["connect_args"]["prepare_threshold"] is None
    assert pg_serverless_kwargs["connect_args"]["sslmode"] == "require"

    local_sqlite_kwargs = build_engine_kwargs("sqlite:///./tracemind.db", is_vercel=False)
    assert local_sqlite_kwargs["connect_args"] == {"check_same_thread": False, "timeout": 30.0}


def test_postgresql_ddl_compilation_and_idempotent_migrations():
    pg_dialect = postgresql.dialect()
    compiled_tables = []
    for table in Base.metadata.sorted_tables:
        ddl = str(CreateTable(table).compile(dialect=pg_dialect))
        assert "CREATE TABLE" in ddl
        compiled_tables.append(table.name)

    assert {"investigations", "evidence_files", "evidence_records", "ecve_findings", "review_audit_logs"} <= set(
        compiled_tables
    )

    stmts = get_postgres_migration_statements()
    assert len(stmts) >= 4
    assert all("IF NOT EXISTS" in s for s in stmts)


def test_postgres_mixed_datetime_and_varchar_safety():
    naive_ts = datetime(2026, 12, 10, 9, 15, 0)
    aware_ts = datetime(2026, 12, 10, 9, 30, 0, tzinfo=timezone.utc)

    ra = EvidenceRecord(
        id="REC-A",
        evidence_id="EVD-A",
        investigation_id="INV-X",
        source_filename="a" * 320 + ".txt",
        page_or_row="Row " + ("9" * 90),
        record_index=0,
        content="Arjun Mehta logged in unexpectedly",
        timestamp_normalized=naive_ts,
        entities_json=[],
    )
    rb = EvidenceRecord(
        id="REC-B",
        evidence_id="EVD-B",
        investigation_id="INV-X",
        source_filename="b" * 320 + ".txt",
        page_or_row="Line " + ("8" * 90),
        record_index=1,
        content="Arjun Mehta did not authorise login from 103.45.67.89",
        timestamp_normalized=aware_ts,
        entities_json=[],
    )

    prox = correlation_service.compute_temporal_proximity(ra, rb)
    assert prox is not None and 0.9 < prox <= 1.0

    # Ensure long filenames/locations/methodologies clamp cleanly to PostgreSQL column bounds
    findings = build_ecve_findings(
        investigation_id="INV-X",
        records=[ra, rb],
        correlations=[
            {
                "record_a": ra,
                "record_b": rb,
                "combined_score": 0.72,
                "methods": ["m" * 300],
                "entity_matches": [{"type": "IP", "value": "103.45.67.89"}],
                "breakdown": {"semantic_E": 0.7, "entity_M": 0.6, "temporal_T": 0.9},
            }
        ],
        timeline_events=[],
        consistency_findings=[],
    )
    for fnd in findings:
        assert len(fnd.title or "") <= 255
        assert len(fnd.source_filename or "") <= 255
        assert len(fnd.page_or_timestamp or "") <= 128
        assert len(fnd.matching_methodology or "") <= 255
        assert len(fnd.uncertainty_indicator or "") <= 64


def test_effective_config_survives_cold_start_race(tmp_path, monkeypatch):
    db_file = tmp_path / "race.db"
    eng = create_engine(f"sqlite:///{db_file.as_posix()}", future=True)
    Base.metadata.create_all(bind=eng)
    SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=eng, future=True)
    db = SessionLocal()

    # Pre-seed row 1 out-of-band, then simulate first query missing cache followed by IntegrityError
    other = SessionLocal()
    other.add(get_effective_config(other))
    other.close()

    original_commit = db.commit
    calls = {"n": 0}

    def flaky_commit():
        calls["n"] += 1
        if calls["n"] == 1:
            raise IntegrityError("INSERT", {}, Exception("duplicate key"))
        return original_commit()

    query_calls = {"n": 0}
    orig_query = db.query

    def stale_first_query(*args, **kwargs):
        q = orig_query(*args, **kwargs)
        orig_filter = q.filter

        def patched_filter(*f_args, **f_kwargs):
            fq = orig_filter(*f_args, **f_kwargs)
            orig_first = fq.first

            def patched_first():
                query_calls["n"] += 1
                if query_calls["n"] == 1:
                    return None
                return orig_first()

            fq.first = patched_first
            return fq

        q.filter = patched_filter
        return q

    monkeypatch.setattr(db, "commit", flaky_commit)
    monkeypatch.setattr(db, "query", stale_first_query)

    cfg = get_effective_config(db)
    assert cfg is not None and cfg.id == 1
    db.close()
    eng.dispose()


def _make_isolated_client(db_file: Path):
    from app.database import get_db as real_get_db
    from app.main import app

    eng = create_engine(
        f"sqlite:///{db_file.as_posix()}",
        connect_args={"check_same_thread": False},
        future=True,
    )

    @event.listens_for(eng, "connect")
    def _fk_on(dbapi_conn, _):
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA foreign_keys=ON")
        cur.close()

    SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=eng, future=True)
    Base.metadata.create_all(bind=eng)

    def override_get_db():
        db = SessionLocal()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[real_get_db] = override_get_db
    return eng, app


def test_cross_instance_persistence_and_durable_supabase_storage(tmp_path, monkeypatch):
    from tests.conftest import TEST_INVESTIGATOR_UID, TEST_JWT_SECRET, TEST_SUPABASE_URL, make_supabase_token

    buckets, objects, _ = _install_mock_cloud_storage(monkeypatch)
    db_file = tmp_path / "persistent.db"
    upload_dir = tmp_path / "ephemeral_uploads"

    monkeypatch.setattr(settings, "db_url", f"sqlite:///{db_file.as_posix()}")
    monkeypatch.setattr(settings, "upload_dir", str(upload_dir))
    monkeypatch.setattr(settings, "object_storage_provider", "supabase")
    monkeypatch.setattr(settings, "supabase_url", "https://mock-proj.supabase.co")
    monkeypatch.setattr(settings, "supabase_service_role_key", "mock-service-role-key")
    monkeypatch.setattr(settings, "supabase_storage_bucket", "tracemind-evidence")
    monkeypatch.setattr(settings, "supabase_jwt_secret", TEST_JWT_SECRET)
    monkeypatch.setattr(settings, "allowed_user_ids", TEST_INVESTIGATOR_UID)
    auth_hdrs = {
        "Authorization": f"Bearer {make_supabase_token(sub=TEST_INVESTIGATOR_UID, issuer='https://mock-proj.supabase.co/auth/v1')}"
    }

    # --- Instance A: create case, upload evidence, analyze, verify finding ---
    eng_a, app_a = _make_isolated_client(db_file)
    try:
        with TestClient(app_a, headers=auth_hdrs) as client_a:
            health = client_a.get("/api/health").json()
            assert health["object_storage_backend"] == "supabase"

            inv_res = client_a.post(
                "/api/investigations",
                json={
                    "investigation_id": "TM-PERSIST-01",
                    "title": "Cross-Instance Persistence Verification",
                    "description": "Verify DB + Supabase Storage survive ephemeral /tmp wipes.",
                },
            )
            assert inv_res.status_code == 201, inv_res.text
            inv_id = inv_res.json()["id"]

            csv_bytes = (
                b"timestamp,user,ip,location,action,status\n"
                b"2026-12-10T08:55:00Z,arjun.mehta,192.168.1.15,Delhi Office,Login,Success\n"
                b"2026-12-10T09:23:00Z,arjun.mehta,103.45.67.89,Unknown External,Login,Success\n"
            )
            stmt_bytes = (
                b"I am Arjun Mehta. At 09:35 UTC I did not recognise the login from 103.45.67.89.\n"
            )

            up_res = client_a.post(
                "/api/evidence/upload",
                data={"investigation_id": inv_id, "storage_mode": "LOCAL"},
                files=[
                    ("files", ("login_logs.csv", csv_bytes, "text/csv")),
                    ("files", ("employee_statement.txt", stmt_bytes, "text/plain")),
                ],
            )
            assert up_res.status_code == 201, up_res.text
            uploaded = up_res.json()
            assert len(uploaded) == 2
            assert all(item["storage_mode"] == "CLOUD" for item in uploaded)
            assert all((item["cloud_storage_path"] or "").startswith("supabase://tracemind-evidence/originals/") for item in uploaded)
            assert buckets["tracemind-evidence"]["public"] is False
            assert len(objects) == 4  # 2 originals + 2 working copies

            login_ev_id = next(item["id"] for item in uploaded if item["original_filename"] == "login_logs.csv")

            run_res = client_a.post(f"/api/analysis/{inv_id}/run")
            assert run_res.status_code == 200, run_res.text

            ecve_res = client_a.get(f"/api/verification/{inv_id}")
            assert ecve_res.status_code == 200, ecve_res.text
            finding_id = ecve_res.json()["observed_facts"][0]["id"]

            rev_res = client_a.post(
                f"/api/verification/{finding_id}/review",
                json={
                    "target_type": "ECVE_FINDING",
                    "review_status": "ACCEPTED",
                    "reviewer_notes": "Confirmed on Instance A",
                    "reviewer": "Lead Investigator",
                },
            )
            assert rev_res.status_code == 200, rev_res.text
    finally:
        app_a.dependency_overrides.clear()
        eng_a.dispose()

    # Simulate Vercel serverless ephemeral /tmp disk wipe between cold starts
    shutil.rmtree(upload_dir, ignore_errors=True)
    settings.originals_dir.mkdir(parents=True, exist_ok=True)
    settings.working_dir.mkdir(parents=True, exist_ok=True)
    settings.reports_dir.mkdir(parents=True, exist_ok=True)

    # --- Instance B: fresh engine + client with empty local upload_dir ---
    eng_b, app_b = _make_isolated_client(db_file)
    try:
        with TestClient(app_b, headers=auth_hdrs) as client_b:
            inv_list = client_b.get("/api/investigations").json()
            assert any(i["id"] == inv_id for i in inv_list)

            ecve_after = client_b.get(f"/api/verification/{inv_id}").json()
            assert any(f["id"] == finding_id and f["review_status"] == "ACCEPTED" for f in ecve_after["observed_facts"])
            assert len(ecve_after["audit_logs"]) >= 1

            # Integrity re-verification must fetch from durable Supabase Storage even though local /tmp is empty
            integ = client_b.get(f"/api/evidence/{login_ev_id}/integrity")
            assert integ.status_code == 200, integ.text
            integ_body = integ.json()
            assert integ_body["integrity_verified"] is True
            assert integ_body["original_exists"] is True
            assert integ_body["working_exists"] is True
            assert "durable cloud object storage" in integ_body["disclaimer"]

            # Original evidence download must stream from durable object storage
            dl = client_b.get(f"/api/evidence/{login_ev_id}/download")
            assert dl.status_code == 200, dl.text
            assert dl.content == csv_bytes

            # PDF report generation must succeed and archive PDF to durable object storage
            rep = client_b.post(f"/api/reports/{inv_id}/generate")
            assert rep.status_code == 200, rep.text
            assert rep.content.startswith(b"%PDF")
            assert any(k.startswith(f"tracemind-evidence/reports/{inv_id}/") for k in objects.keys())

            # Deleting evidence must remove DB record, durable original + working objects, and persist provenance
            del_res = client_b.delete(f"/api/evidence/{login_ev_id}")
            assert del_res.status_code == 204, del_res.text
            remaining_ev = client_b.get("/api/evidence", params={"investigation_id": inv_id}).json()
            assert len(remaining_ev) == 1
            assert not any("login_logs.csv" in k for k in objects.keys())

            prov = client_b.get(f"/api/provenance/{inv_id}").json()["events"]
            actions = {p["action_type"] for p in prov}
            assert {"REPORT_GENERATED", "EVIDENCE_DELETED", "FINDING_VERIFIED"}.issubset(actions)
    finally:
        app_b.dependency_overrides.clear()
        eng_b.dispose()


def test_vercel_blob_adapter_roundtrip(tmp_path, monkeypatch):
    from tests.conftest import TEST_INVESTIGATOR_UID, TEST_JWT_SECRET, TEST_SUPABASE_URL, make_supabase_token

    _, _, blobs = _install_mock_cloud_storage(monkeypatch)
    db_file = tmp_path / "blob.db"
    upload_dir = tmp_path / "blob_uploads"

    monkeypatch.setattr(settings, "db_url", f"sqlite:///{db_file.as_posix()}")
    monkeypatch.setattr(settings, "upload_dir", str(upload_dir))
    monkeypatch.setattr(settings, "object_storage_provider", "vercel_blob")
    monkeypatch.setattr(settings, "supabase_url", TEST_SUPABASE_URL)
    monkeypatch.setattr(settings, "supabase_jwt_secret", TEST_JWT_SECRET)
    monkeypatch.setattr(settings, "allowed_user_ids", TEST_INVESTIGATOR_UID)
    monkeypatch.setattr(settings, "supabase_service_role_key", "")
    monkeypatch.setattr(settings, "blob_read_write_token", "mock-blob-token")
    auth_hdrs = {"Authorization": f"Bearer {make_supabase_token(sub=TEST_INVESTIGATOR_UID)}"}

    eng, app = _make_isolated_client(db_file)
    try:
        with TestClient(app, headers=auth_hdrs) as client:
            inv_id = client.post(
                "/api/investigations",
                json={"investigation_id": "TM-BLOB-01", "title": "Blob Test"},
            ).json()["id"]
            payload = b"2026-12-10T09:00:00Z User authenticated from 192.168.1.15"
            up = client.post(
                "/api/evidence/upload",
                data={"investigation_id": inv_id},
                files=[("files", ("auth.txt", payload, "text/plain"))],
            )
            assert up.status_code == 201, up.text
            ev = up.json()[0]
            assert ev["storage_mode"] == "CLOUD"
            assert (ev["cloud_storage_path"] or "").startswith("vercel-blob://")
            assert len(blobs) == 2

            shutil.rmtree(upload_dir, ignore_errors=True)
            dl = client.get(f"/api/evidence/{ev['id']}/download")
            assert dl.status_code == 200 and dl.content == payload
            assert client.get(f"/api/evidence/{ev['id']}/integrity").json()["integrity_verified"] is True

            assert client.delete(f"/api/evidence/{ev['id']}").status_code == 204
            assert len(blobs) == 0
    finally:
        app.dependency_overrides.clear()
        eng.dispose()


def test_supabase_sb_secret_headers_and_private_bucket_enforcement(monkeypatch):
    sb_secret_key = "sb_secret_test_non_jwt_token_value"
    buckets, objects, _ = _install_mock_cloud_storage(monkeypatch, expected_supabase_key=sb_secret_key)

    monkeypatch.setattr(settings, "object_storage_provider", "supabase")
    monkeypatch.setattr(settings, "supabase_url", "https://mock-proj.supabase.co")
    monkeypatch.setattr(settings, "supabase_service_role_key", sb_secret_key)
    monkeypatch.setattr(settings, "supabase_storage_bucket", "tracemind-evidence")

    hdrs = storage_service._supabase_headers("application/pdf")
    assert hdrs["apikey"] == sb_secret_key
    assert "Authorization" not in hdrs
    assert hdrs["Content-Type"] == "application/pdf"

    key = storage_service.build_object_key("healthcheck", "verify", "probe.txt")
    backend, ref = storage_service.store_object_bytes(key, b"synthetic-bytes", "text/plain")
    assert backend == "supabase" and ref == f"supabase://tracemind-evidence/{key}"
    assert buckets["tracemind-evidence"]["public"] is False

    info = storage_service.inspect_supabase_bucket("tracemind-evidence")
    assert info["exists"] is True and info["private"] is True

    fetched = storage_service.fetch_object_bytes(ref)
    assert fetched == b"synthetic-bytes"
    storage_service.delete_object_pair(ref)
    assert storage_service.fetch_object_bytes(ref) is None
    assert len(objects) == 0

    # Existing public bucket must be rejected strictly
    storage_service._SUPABASE_BUCKET_VERIFIED.clear()
    buckets["tracemind-evidence"]["public"] = True
    with pytest.raises(RuntimeError, match="must be private"):
        storage_service.store_object_bytes(key, b"should-reject", "text/plain")
