"""Comprehensive regression tests for Supabase Auth, Guest Mode, User Isolation, Quotas, and Cleanup."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import io
import json
import time
import zipfile

from cryptography.hazmat.primitives.asymmetric import rsa
import httpx
import jwt

from app.auth.supabase_auth import LEGACY_LOCAL_UID, reset_auth_caches
from app.config import settings
from app.models.entities import (
    AnalysisJob,
    CleanupAuditLog,
    EvidenceFile,
    GuestWorkspace,
    Investigation,
    QuotaReservation,
    WorkspaceMember,
)
from app.services.analysis_job_service import recover_stale_jobs
from app.services.cleanup_service import cleanup_expired_guests, cleanup_guest_workspace
from app.services.rate_limit_service import reset_rate_limiter
from tests.conftest import TEST_INVESTIGATOR_UID, TEST_SUPABASE_URL, make_supabase_token

INVESTIGATOR_B_UID = "22222222-2222-2222-2222-222222222222"
UNAPPROVED_UID = "33333333-3333-3333-3333-333333333333"
GUEST_A_UID = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
GUEST_B_UID = "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb"


def _zip_bytes(entries: list[tuple[str, bytes]]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, data in entries:
            zf.writestr(name, data)
    return buf.getvalue()


# ============================================================
# 1. AUTHENTICATION & AUTHORIZATION
# ============================================================

def test_auth_missing_invalid_expired_and_unapproved_tokens(test_ctx, monkeypatch):
    make_client = test_ctx["make_client"]
    make_token = test_ctx["make_token"]

    # 1. Missing token rejected on all protected routes
    unauth = make_client(None)
    assert unauth.get("/api/auth/session").status_code == 401
    assert unauth.get("/api/investigations").status_code == 401
    assert unauth.post("/api/demo/load").status_code == 401

    # 2. Invalid signature / malformed / alg=none rejected
    assert make_client("not.a.jwt").get("/api/auth/session").status_code == 401
    wrong_sig = make_token(sub=TEST_INVESTIGATOR_UID, secret="wrong-secret-32-bytes-long-12345")
    assert make_client(wrong_sig).get("/api/auth/session").status_code == 401
    wrong_aud = make_token(sub=TEST_INVESTIGATOR_UID, audience="wrong-aud")
    assert make_client(wrong_aud).get("/api/auth/session").status_code == 401
    anon_key_role = make_token(sub=TEST_INVESTIGATOR_UID, role="anon")
    assert make_client(anon_key_role).get("/api/auth/session").status_code == 401

    # 3. Expired token rejected
    expired = make_token(sub=TEST_INVESTIGATOR_UID, exp_delta_seconds=-60)
    assert make_client(expired).get("/api/auth/session").status_code == 401

    # 4. Valid approved investigator access
    inv_res = test_ctx["client"].get("/api/auth/session")
    assert inv_res.status_code == 200
    assert inv_res.json()["account_type"] == "investigator"
    assert inv_res.json()["uid"] == TEST_INVESTIGATOR_UID

    # 5. Unapproved permanent account rejected (403)
    unapproved = make_token(sub=UNAPPROVED_UID, is_anonymous=False, email="outsider@example.com")
    r_unapproved = make_client(unapproved).get("/api/auth/session")
    assert r_unapproved.status_code == 403
    assert r_unapproved.json()["detail"]["code"] == "INVESTIGATOR_NOT_APPROVED"

    # DB-managed WorkspaceMember approval also grants investigator access
    db = test_ctx["SessionLocal"]()
    try:
        db.add(WorkspaceMember(uid=UNAPPROVED_UID, email="outsider@example.com", is_active=True))
        db.commit()
    finally:
        db.close()
    r_member = make_client(unapproved).get("/api/auth/session")
    assert r_member.status_code == 200
    assert r_member.json()["account_type"] == "investigator"

    # 6. Anonymous guest authentication
    guest_tok = make_token(sub=GUEST_A_UID, is_anonymous=True)
    r_guest = make_client(guest_tok).get("/api/auth/session")
    assert r_guest.status_code == 200
    assert r_guest.json()["account_type"] == "guest"
    assert r_guest.json()["is_anonymous"] is True
    assert r_guest.json()["workspace_expires_at"] is not None

    # 7. Missing auth configuration fails closed (503) — never restores local-default
    monkeypatch.setattr(settings, "supabase_url", "")
    monkeypatch.setattr(settings, "supabase_jwks_url", "")
    monkeypatch.setattr(settings, "supabase_jwt_secret", "")
    assert test_ctx["client"].get("/api/investigations").status_code == 503


def test_auth_rs256_jwks_and_provider_failure(test_ctx, monkeypatch):
    from app.auth import supabase_auth

    reset_auth_caches()
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    public_key = private_key.public_key()
    jwk_dict = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(public_key))
    jwk_dict["kid"] = "test-kid-1"
    jwk_dict["use"] = "sig"
    jwk_dict["alg"] = "RS256"

    class _FakeSigningKey:
        def __init__(self, key):
            self.key = key

    class _FakeJWKClient:
        def __init__(self, fail=False):
            self.fail = fail

        def get_signing_key_from_jwt(self, token):
            if self.fail:
                raise jwt.PyJWKClientConnectionError("JWKS unreachable")
            return _FakeSigningKey(jwt.algorithms.RSAAlgorithm.from_jwk(json.dumps(jwk_dict)))

    now = datetime.now(timezone.utc)
    rs_token = jwt.encode(
        {
            "sub": GUEST_A_UID,
            "role": "authenticated",
            "aud": "authenticated",
            "iss": f"{TEST_SUPABASE_URL}/auth/v1",
            "iat": int(now.timestamp()),
            "exp": int((now + timedelta(minutes=30)).timestamp()),
            "is_anonymous": True,
        },
        private_key,
        algorithm="RS256",
        headers={"kid": "test-kid-1"},
    )

    monkeypatch.setattr(supabase_auth, "_get_jwks_client", lambda url: _FakeJWKClient(fail=False))
    res_ok = test_ctx["make_client"](rs_token).get("/api/auth/session")
    assert res_ok.status_code == 200
    assert res_ok.json()["uid"] == GUEST_A_UID

    # Provider failure fails closed with 503
    monkeypatch.setattr(supabase_auth, "_get_jwks_client", lambda url: _FakeJWKClient(fail=True))
    res_fail = test_ctx["make_client"](rs_token).get("/api/auth/session")
    assert res_fail.status_code == 503
    assert res_fail.json()["detail"]["code"] == "AUTH_PROVIDER_UNAVAILABLE"


def test_auth_userinfo_fallback_provider_failure(test_ctx, monkeypatch):
    monkeypatch.setattr(settings, "supabase_jwt_secret", "")
    token = make_supabase_token(sub=GUEST_A_UID, is_anonymous=True)

    class _FailClient:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def get(self, *args, **kwargs):
            raise httpx.ConnectError("network timeout")

    monkeypatch.setattr("app.auth.supabase_auth.httpx.Client", _FailClient)
    res = test_ctx["make_client"](token).get("/api/auth/session")
    assert res.status_code == 503
    assert res.json()["detail"]["code"] == "AUTH_PROVIDER_UNAVAILABLE"


# ============================================================
# 2. STRICT USER DATA ISOLATION (INCLUDING LEGACY local-default)
# ============================================================

def test_strict_cross_user_and_legacy_local_default_isolation(test_ctx, monkeypatch):
    monkeypatch.setattr(settings, "allowed_user_ids", f"{TEST_INVESTIGATOR_UID},{INVESTIGATOR_B_UID}")
    make_client = test_ctx["make_client"]
    make_token = test_ctx["make_token"]

    client_inv_a = test_ctx["client"]
    client_inv_b = make_client(make_token(sub=INVESTIGATOR_B_UID, is_anonymous=False, email="invb@test.local"))
    client_guest_a = make_client(make_token(sub=GUEST_A_UID, is_anonymous=True))
    client_guest_b = make_client(make_token(sub=GUEST_B_UID, is_anonymous=True))

    # Seed historical local-default investigation directly in DB
    db = test_ctx["SessionLocal"]()
    try:
        db.add(
            Investigation(
                id="LEGACY-INV-01",
                owner_uid=LEGACY_LOCAL_UID,
                title="Historical Legacy Case",
                description="Must remain inaccessible",
                notes="",
                status="ACTIVE",
            )
        )
        db.commit()
    finally:
        db.close()

    # Neither guest nor investigator can access legacy local-default data
    assert client_inv_a.get("/api/investigations/LEGACY-INV-01").status_code == 404
    assert client_guest_a.get("/api/investigations/LEGACY-INV-01").status_code == 404
    assert all(i["id"] != "LEGACY-INV-01" for i in client_inv_a.get("/api/investigations").json())

    # User A (Guest A) creates investigation, uploads evidence, runs real analysis
    inv_a_res = client_guest_a.post(
        "/api/investigations",
        json={"title": "Guest A Private Case", "description": "Secret_Marker_Alpha"},
    )
    assert inv_a_res.status_code == 201
    inv_a_id = inv_a_res.json()["id"]

    up_a = client_guest_a.post(
        "/api/evidence/upload",
        data={"investigation_id": inv_a_id},
        files=[
            (
                "files",
                (
                    "alpha_logs.txt",
                    b"2026-03-14T10:00:00Z Secret_Marker_Alpha login from 203.0.113.50 for TXN-777\n",
                    "text/plain",
                ),
            ),
            (
                "files",
                (
                    "alpha_chat.txt",
                    b"2026-03-14T10:05:00Z Arjun confirmed TXN-777 transfer Secret_Marker_Alpha\n",
                    "text/plain",
                ),
            ),
        ],
    )
    assert up_a.status_code == 201
    ev_a_id = up_a.json()[0]["id"]

    run_a = client_guest_a.post(f"/api/analysis/{inv_a_id}/run")
    assert run_a.status_code == 200
    ver_a = client_guest_a.get(f"/api/verification/{inv_a_id}").json()
    finding_a_id = (ver_a["observed_facts"] + ver_a["correlated_findings"])[0]["id"]
    gaps_a = client_guest_a.get(f"/api/gaps/{inv_a_id}").json()["gaps"]

    # User B (Guest B and Investigator B) cannot read, modify, delete, download, analyze, search, verify, or report User A's data
    for attacker in (client_guest_b, client_inv_b):
        assert attacker.get(f"/api/investigations/{inv_a_id}").status_code == 404
        assert attacker.patch(f"/api/investigations/{inv_a_id}", json={"title": "Hacked"}).status_code == 404
        assert attacker.delete(f"/api/investigations/{inv_a_id}").status_code == 404
        assert attacker.get(f"/api/evidence/{ev_a_id}").status_code == 404
        assert attacker.get(f"/api/evidence/{ev_a_id}/preview").status_code == 404
        assert attacker.get(f"/api/evidence/{ev_a_id}/download").status_code == 404
        assert attacker.get(f"/api/evidence/{ev_a_id}/integrity").status_code == 404
        assert attacker.delete(f"/api/evidence/{ev_a_id}").status_code == 404
        assert attacker.post(f"/api/analysis/{inv_a_id}/run").status_code == 404
        assert attacker.post(f"/api/analysis/{inv_a_id}/jobs").status_code == 404
        assert attacker.get(f"/api/analysis/{inv_a_id}/graph").status_code == 404
        assert attacker.get(f"/api/timeline/{inv_a_id}").status_code == 404
        assert attacker.get(f"/api/consistency/{inv_a_id}").status_code == 404
        assert attacker.post(f"/api/reports/{inv_a_id}/generate").status_code == 404
        assert (
            attacker.post(
                f"/api/verification/{finding_a_id}/review",
                json={"review_status": "REJECTED", "reviewer_notes": "Hijack", "target_type": "ECVE_FINDING"},
            ).status_code
            == 404
        )
        if gaps_a:
            assert (
                attacker.post(
                    f"/api/gaps/{gaps_a[0]['id']}/review",
                    json={"resolution_status": "RESOLVED", "reviewer_notes": "Hijack"},
                ).status_code
                == 404
            )
        # Dashboard & global search isolation
        dash_b = attacker.get("/api/dashboard").json()
        assert dash_b["total_investigations"] == 0
        assert dash_b["uploaded_evidence_files"] == 0
        search_b = attacker.get("/api/search", params={"q": "Secret_Marker_Alpha"}).json()
        assert search_b["hits"] == []

    # Archive staging session isolation
    zb = _zip_bytes([("doc.txt", b"2026-03-14T10:00:00Z Archive doc test.\n")])
    prev = client_guest_a.post(
        "/api/evidence/archive/preview",
        data={"investigation_id": inv_a_id},
        files={"file": ("case.zip", zb, "application/zip")},
    )
    assert prev.status_code == 200
    token_a = prev.json()["preview_token"]
    assert (
        client_guest_b.post(
            "/api/evidence/archive/import",
            json={"investigation_id": inv_a_id, "preview_token": token_a},
        ).status_code
        == 404
    )

    # Guest cannot access permanent investigator's workspace
    inv_priv = client_inv_a.post("/api/investigations", json={"title": "Investigator Private"}).json()["id"]
    assert client_guest_a.get(f"/api/investigations/{inv_priv}").status_code == 404


# ============================================================
# 3. LIVE GUEST MODE END-TO-END FUNCTIONALITY
# ============================================================

def test_guest_full_live_workflow_and_session_refresh(test_ctx):
    make_client = test_ctx["make_client"]
    make_token = test_ctx["make_token"]
    guest_tok = make_token(sub=GUEST_A_UID, is_anonymous=True)
    guest = make_client(guest_tok)

    # Privacy acknowledgement
    assert guest.get("/api/auth/session").json()["privacy_acknowledged"] is False
    assert guest.post("/api/auth/guest/acknowledge").json()["privacy_acknowledged"] is True

    # Guest loads built-in demo inside isolated workspace
    demo = guest.post("/api/demo/load")
    assert demo.status_code == 200, demo.text
    demo_id = demo.json()["investigation_id"]
    assert demo_id.startswith("DEMO-")
    assert len(demo.json()["ingested_evidence_ids"]) == 8

    # Guest creates own investigation, uploads evidence, runs real analysis, explores all modules, generates PDF
    inv = guest.post("/api/investigations", json={"title": "Evaluator Test Case"}).json()
    inv_id = inv["id"]
    up = guest.post(
        "/api/evidence/upload",
        data={"investigation_id": inv_id},
        files=[
            ("files", ("chat.txt", b"2026-03-14 10:45:00 IST Priya: Confirm TXN-2048 for Rs 25,000\n", "text/plain")),
            ("files", ("ledger.csv", b"txn,timestamp,amount\nTXN-2048,2026-03-14 09:02:00 IST,35000\n", "text/csv")),
        ],
    )
    assert up.status_code == 201
    ev_id = up.json()[0]["id"]

    run = guest.post(f"/api/analysis/{inv_id}/run")
    assert run.status_code == 200
    assert run.json()["records_analyzed"] >= 2

    assert guest.get(f"/api/timeline/{inv_id}").json()["total_events"] >= 2
    assert len(guest.get(f"/api/analysis/{inv_id}/graph").json()["nodes"]) >= 2
    assert guest.get(f"/api/consistency/{inv_id}").status_code == 200

    ver = guest.get(f"/api/verification/{inv_id}").json()
    fid = (ver["observed_facts"] + ver["correlated_findings"])[0]["id"]
    assert (
        guest.post(
            f"/api/verification/{fid}/review",
            json={"review_status": "ACCEPTED", "reviewer_notes": "Verified by evaluator", "target_type": "ECVE_FINDING"},
        ).status_code
        == 200
    )

    rep = guest.post(f"/api/reports/{inv_id}/generate")
    assert rep.status_code == 200
    assert rep.content.startswith(b"%PDF-")

    # Guest deletes own evidence
    assert guest.delete(f"/api/evidence/{ev_id}").status_code == 204

    # Simulated page refresh with same anonymous token preserves workspace & usage counters
    guest_refreshed = make_client(guest_tok)
    invs_after = guest_refreshed.get("/api/investigations").json()
    assert {i["id"] for i in invs_after} == {demo_id, inv_id}
    usage = guest_refreshed.get("/api/usage").json()
    assert usage["investigations_used"] == 2
    assert usage["analyses_hour_used"] == 2
    assert usage["reports_hour_used"] == 1


# ============================================================
# 4. RESOURCE PROTECTION, QUOTAS, CONCURRENCY, ATOMICITY, QUEUE
# ============================================================

def test_guest_quotas_atomic_reservations_emergency_flags_and_queue_recovery(test_ctx, monkeypatch):
    make_client = test_ctx["make_client"]
    make_token = test_ctx["make_token"]
    guest = make_client(make_token(sub=GUEST_A_UID, is_anonymous=True))

    # Investigation limit (set low to test boundary)
    monkeypatch.setattr(settings, "guest_max_investigations", 2)
    inv1 = guest.post("/api/investigations", json={"title": "Case 1"}).json()["id"]
    inv2 = guest.post("/api/investigations", json={"title": "Case 2"}).json()["id"]
    r3 = guest.post("/api/investigations", json={"title": "Case 3"})
    assert r3.status_code == 429
    assert r3.json()["detail"]["code"] == "QUOTA_EXCEEDED"

    # Upload size & total storage limits
    monkeypatch.setattr(settings, "guest_max_file_size_mb", 1)
    monkeypatch.setattr(settings, "guest_max_total_storage_mb", 1)
    too_big = guest.post(
        "/api/evidence/upload",
        data={"investigation_id": inv1},
        files=[("files", ("big.txt", b"A" * (1024 * 1024 + 10), "text/plain"))],
    )
    assert too_big.status_code == 413

    # Upload 600 KB twice -> second fails total storage quota
    ok_part = guest.post(
        "/api/evidence/upload",
        data={"investigation_id": inv1},
        files=[("files", ("part1.txt", b"2026-03-14T10:00:00Z " + b"x" * (600 * 1024), "text/plain"))],
    )
    assert ok_part.status_code == 201
    over_total = guest.post(
        "/api/evidence/upload",
        data={"investigation_id": inv2},
        files=[("files", ("part2.txt", b"2026-03-14T10:00:00Z " + b"y" * (600 * 1024), "text/plain"))],
    )
    assert over_total.status_code == 413

    # Archive extraction limits (guest_max_archive_files)
    monkeypatch.setattr(settings, "guest_max_archive_files", 2)
    z3 = _zip_bytes([(f"f{i}.txt", b"2026-03-14T10:00:00Z row\n") for i in range(3)])
    z_res = guest.post(
        "/api/evidence/archive/preview",
        data={"investigation_id": inv1},
        files={"file": ("three.zip", z3, "application/zip")},
    )
    assert z_res.status_code == 400

    # Hourly & daily ML analysis limits + atomic concurrency reservation
    monkeypatch.setattr(settings, "guest_max_analyses_per_hour", 2)
    monkeypatch.setattr(settings, "guest_max_analyses_per_day", 3)
    from app.auth.supabase_auth import WorkspaceUser
    from app.services.quota_service import reserve_analysis_quota

    user_obj = WorkspaceUser(uid=GUEST_A_UID, account_type="guest", is_anonymous=True)

    def _try_reserve(_idx: int) -> int:
        db = test_ctx["SessionLocal"]()
        try:
            reserve_analysis_quota(db, user_obj, inv1)
            return 200
        except Exception as exc:
            return getattr(exc, "status_code", 500)
        finally:
            db.close()

    with ThreadPoolExecutor(max_workers=5) as pool:
        statuses = list(pool.map(_try_reserve, range(5)))
    assert statuses.count(200) == 2
    assert statuses.count(429) == 3

    # Next HTTP run hits hourly 429 with Retry-After header
    r_ml_429 = guest.post(f"/api/analysis/{inv1}/run")
    assert r_ml_429.status_code == 429
    assert "Retry-After" in r_ml_429.headers

    # Daily ML quota enforcement (even if hourly limit is raised)
    monkeypatch.setattr(settings, "guest_max_analyses_per_hour", 10)
    monkeypatch.setattr(settings, "guest_max_analyses_per_day", 2)
    assert guest.post(f"/api/analysis/{inv1}/run").status_code == 429

    # Global guest ML quota enforcement across different guests
    monkeypatch.setattr(settings, "guest_max_analyses_per_day", 25)
    monkeypatch.setattr(settings, "global_guest_analyses_per_hour", 2)
    guest_b = make_client(make_token(sub=GUEST_B_UID, is_anonymous=True))
    inv_b = guest_b.post("/api/investigations", json={"title": "Guest B"}).json()["id"]
    guest_b.post(
        "/api/evidence/upload",
        data={"investigation_id": inv_b},
        files=[("files", ("b.txt", b"2026-03-14T10:00:00Z event B\n", "text/plain"))],
    )
    assert guest_b.post(f"/api/analysis/{inv_b}/run").status_code == 429

    # Report generation limits
    monkeypatch.setattr(settings, "guest_max_reports_per_hour", 1)
    assert guest.post(f"/api/reports/{inv1}/generate").status_code == 200
    assert guest.post(f"/api/reports/{inv1}/generate").status_code == 429

    # Emergency guest feature controls
    monkeypatch.setattr(settings, "guest_ml_enabled", False)
    assert guest.post(f"/api/analysis/{inv1}/run").status_code == 503
    monkeypatch.setattr(settings, "guest_uploads_enabled", False)
    assert (
        guest.post(
            "/api/evidence/upload",
            data={"investigation_id": inv1},
            files=[("files", ("x.txt", b"hello", "text/plain"))],
        ).status_code
        == 503
    )
    monkeypatch.setattr(settings, "guest_reports_enabled", False)
    assert guest.post(f"/api/reports/{inv1}/generate").status_code == 503


def test_analysis_queue_duplicate_prevention_cancel_and_stale_recovery(test_ctx, monkeypatch):
    monkeypatch.setattr(settings, "guest_max_analyses_per_hour", 10)
    monkeypatch.setattr(settings, "guest_max_analyses_per_day", 25)
    monkeypatch.setattr(settings, "global_guest_analyses_per_hour", 40)

    guest = test_ctx["make_client"](test_ctx["make_token"](sub=GUEST_A_UID, is_anonymous=True))
    inv_id = guest.post("/api/investigations", json={"title": "Queue Case"}).json()["id"]
    guest.post(
        "/api/evidence/upload",
        data={"investigation_id": inv_id},
        files=[("files", ("q.txt", b"2026-03-14T10:00:00Z User login from 203.0.113.10\n", "text/plain"))],
    )

    # Seed a stale RUNNING job to verify stale recovery AND queue behavior
    db = test_ctx["SessionLocal"]()
    try:
        stale_job = AnalysisJob(
            id="JOB-STALE1",
            investigation_id=inv_id,
            owner_uid=INVESTIGATOR_B_UID,
            account_type="investigator",
            status="RUNNING",
            stage="ANALYZING_PIPELINE",
            created_at=datetime.now(timezone.utc) - timedelta(minutes=30),
            started_at=datetime.now(timezone.utc) - timedelta(minutes=30),
            heartbeat_at=datetime.now(timezone.utc) - timedelta(minutes=25),
        )
        # Need matching parent investigation for FK
        db.add(Investigation(id="INV-OTHER", owner_uid=INVESTIGATOR_B_UID, title="Other"))
        db.flush()
        stale_job.investigation_id = "INV-OTHER"
        db.add(stale_job)
        db.commit()

        recovered = recover_stale_jobs(db)
        assert recovered == 1
        db.refresh(stale_job)
        assert stale_job.status == "FAILED"
    finally:
        db.close()

    # Seed a healthy RUNNING job by another user so guest job enters QUEUED
    db = test_ctx["SessionLocal"]()
    try:
        active_other = AnalysisJob(
            id="JOB-ACTIVE1",
            investigation_id="INV-OTHER",
            owner_uid=INVESTIGATOR_B_UID,
            account_type="investigator",
            status="RUNNING",
            stage="ANALYZING_PIPELINE",
            created_at=datetime.now(timezone.utc),
            started_at=datetime.now(timezone.utc),
            heartbeat_at=datetime.now(timezone.utc),
        )
        db.add(active_other)
        db.commit()
    finally:
        db.close()

    # Submit queued job -> 202 Accepted
    sub1 = guest.post(f"/api/analysis/{inv_id}/jobs")
    assert sub1.status_code == 202
    job1 = sub1.json()
    assert job1["status"] == "QUEUED"
    assert job1["queue_position"] == 1

    # Duplicate submission returns existing active job idempotently (200) without creating a second job
    sub2 = guest.post(f"/api/analysis/{inv_id}/jobs")
    assert sub2.status_code == 200
    assert sub2.json()["job_id"] == job1["job_id"]

    # Sync /run rejects while active job is queued (409)
    assert guest.post(f"/api/analysis/{inv_id}/run").status_code == 409

    # Cancel queued job -> releases quota & marks CANCELLED
    cancelled = guest.post(f"/api/analysis/jobs/{job1['job_id']}/cancel")
    assert cancelled.status_code == 200
    assert cancelled.json()["status"] == "CANCELLED"

    # Clear other running job and submit real async job to completion
    db = test_ctx["SessionLocal"]()
    try:
        db.query(AnalysisJob).filter(AnalysisJob.id == "JOB-ACTIVE1").update({"status": "COMPLETED"})
        db.commit()
    finally:
        db.close()

    sub3 = guest.post(f"/api/analysis/{inv_id}/jobs")
    assert sub3.status_code == 202
    jid = sub3.json()["job_id"]
    final_status = None
    for _ in range(40):
        poll = guest.get(f"/api/analysis/jobs/{jid}").json()
        if poll["status"] in ("COMPLETED", "FAILED"):
            final_status = poll
            break
        time.sleep(0.15)
    assert final_status is not None
    assert final_status["status"] == "COMPLETED"
    assert final_status["result"]["records_analyzed"] >= 1


# ============================================================
# 5. EXPIRATION & CLEANUP
# ============================================================

def test_guest_expiration_and_safe_idempotent_cleanup(test_ctx):
    make_client = test_ctx["make_client"]
    make_token = test_ctx["make_token"]

    inv_client = test_ctx["client"]
    guest_expired_client = make_client(make_token(sub=GUEST_A_UID, is_anonymous=True))
    guest_active_job_client = make_client(make_token(sub=GUEST_B_UID, is_anonymous=True))

    # Permanent investigator creates data (must NEVER be deleted by guest cleanup)
    perm_inv_id = inv_client.post("/api/investigations", json={"title": "Permanent Case"}).json()["id"]

    # Guest A creates case + evidence
    g_inv_id = guest_expired_client.post("/api/investigations", json={"title": "Expired Guest Case"}).json()["id"]
    guest_expired_client.post(
        "/api/evidence/upload",
        data={"investigation_id": g_inv_id},
        files=[("files", ("g.txt", b"2026-03-14T10:00:00Z guest evidence\n", "text/plain"))],
    )

    # Guest B creates case + active RUNNING job (must be protected during cleanup)
    gb_inv_id = guest_active_job_client.post("/api/investigations", json={"title": "Active Job Guest"}).json()["id"]
    db = test_ctx["SessionLocal"]()
    try:
        db.query(GuestWorkspace).filter(GuestWorkspace.uid == GUEST_A_UID).update(
            {"expires_at": datetime.now(timezone.utc) - timedelta(hours=2)}
        )
        db.query(GuestWorkspace).filter(GuestWorkspace.uid == GUEST_B_UID).update(
            {"expires_at": datetime.now(timezone.utc) - timedelta(hours=2)}
        )
        db.add(
            AnalysisJob(
                id="JOB-KEEP-ACTIVE",
                investigation_id=gb_inv_id,
                owner_uid=GUEST_B_UID,
                account_type="guest",
                status="RUNNING",
                stage="ANALYZING_PIPELINE",
                created_at=datetime.now(timezone.utc),
                started_at=datetime.now(timezone.utc),
                heartbeat_at=datetime.now(timezone.utc),
            )
        )
        db.commit()
    finally:
        db.close()

    # 1. Expired guest workspace becomes inaccessible immediately
    exp_resp = guest_expired_client.get("/api/investigations")
    assert exp_resp.status_code == 403
    assert exp_resp.json()["detail"]["code"] == "GUEST_WORKSPACE_EXPIRED"

    # 2. Dry-run cleanup reports eligible without deleting
    db = test_ctx["SessionLocal"]()
    try:
        dry = cleanup_expired_guests(db, dry_run=True)
        assert dry["dry_run"] is True
        assert dry["cleaned_count"] == 1  # GUEST_A_UID simulated
        assert dry["skipped_active_count"] == 1  # GUEST_B_UID has RUNNING job
        assert db.query(Investigation).filter(Investigation.id == g_inv_id).first() is not None

        # 3. Actual cleanup removes only eligible expired Guest A data
        res1 = cleanup_expired_guests(db, dry_run=False)
        assert res1["cleaned_count"] == 1
        assert res1["skipped_active_count"] == 1
        assert db.query(Investigation).filter(Investigation.id == g_inv_id).first() is None
        assert db.query(EvidenceFile).filter(EvidenceFile.owner_uid == GUEST_A_UID).count() == 0

        # Permanent investigator & Guest B active-job workspace remain untouched
        assert db.query(Investigation).filter(Investigation.id == perm_inv_id).first() is not None
        assert db.query(Investigation).filter(Investigation.id == gb_inv_id).first() is not None

        # 4. Repeated cleanup execution is safe & idempotent
        res2 = cleanup_expired_guests(db, dry_run=False)
        assert res2["cleaned_count"] == 0
        assert res2["skipped_active_count"] == 1

        # 5. CleanupAuditLog recorded
        assert db.query(CleanupAuditLog).count() >= 2
    finally:
        db.close()
