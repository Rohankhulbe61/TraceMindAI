from datetime import datetime, timedelta, timezone
from concurrent.futures import ThreadPoolExecutor
import pytest
from fastapi import HTTPException
from app.auth.supabase_auth import WorkspaceUser
from app.config import settings
from app.models.entities import GuestWorkspace, Investigation, QuotaReservation, AnalysisJob
from app.services.cleanup_service import cleanup_guest_workspace
from app.services.quota_service import reserve_analysis_quota, _window_reset_info
from app.services.analysis_job_service import _claim_jobs, recover_stale_jobs, _priority

def seed(db, uid="guest", state="COMPLETED"):
    db.add(GuestWorkspace(uid=uid, expires_at=datetime.now(timezone.utc)+timedelta(hours=1)))
    db.add(Investigation(id="INV-"+uid, owner_uid=uid, title="Test case"))
    db.add(QuotaReservation(id="Q-"+uid, owner_uid=uid, account_type="guest",
                            resource_type="ANALYSIS", status=state))
    db.commit()

@pytest.mark.parametrize("state", ["COMPLETED", "FAILED"])
def test_cleanup_preserves_consumed_quota(test_ctx, state):
    with test_ctx["SessionLocal"]() as db:
        seed(db, state=state)
        result = cleanup_guest_workspace(db, "guest", reason="USER_DELETED")
        assert result["status"] == "DELETED"
        assert db.query(Investigation).count() == 0
        used, _ = _window_reset_info(db, owner_uid=None, account_type="guest",
            resource_type="ANALYSIS", window=timedelta(days=1), now=datetime.now(timezone.utc))
        assert used == 1

def test_cleanup_requires_expired_server_record(test_ctx):
    with test_ctx["SessionLocal"]() as db:
        seed(db)
        with pytest.raises(ValueError):
            cleanup_guest_workspace(db, "guest")
        with pytest.raises(ValueError):
            cleanup_guest_workspace(db, "unknown")

def test_failed_usage_blocks_new_analysis(test_ctx, monkeypatch):
    monkeypatch.setattr(settings, "global_guest_analyses_per_hour", 1)
    with test_ctx["SessionLocal"]() as db:
        seed(db, state="FAILED")
        with pytest.raises(HTTPException) as err:
            reserve_analysis_quota(db, WorkspaceUser(uid="guest", account_type="guest"), "INV-guest")
        assert err.value.status_code == 429

def test_ageing_prevents_guest_starvation():
    now = datetime.now(timezone.utc)
    guest = AnalysisJob(id="g", account_type="guest", created_at=now-timedelta(minutes=6))
    investigator = AnalysisJob(id="i", account_type="investigator", created_at=now)
    assert _priority(guest) < _priority(investigator)

def test_parallel_claims_only_one_slot(test_ctx, monkeypatch):
    monkeypatch.setattr(settings, "global_max_concurrent_analyses", 1)
    with test_ctx["SessionLocal"]() as db:
        for i in range(3):
            seed(db, uid=str(i))
            db.add(AnalysisJob(id="J"+str(i), investigation_id="INV-"+str(i),
                               owner_uid=str(i), account_type="investigator"))
        db.commit()
    def claim(_):
        with test_ctx["SessionLocal"]() as db:
            return _claim_jobs(db)
    with ThreadPoolExecutor(max_workers=3) as pool:
        claims = sum(pool.map(claim, range(3)), [])
    assert len(claims) == len(set(claims)) == 1

def test_stale_failure_preserves_usage(test_ctx):
    with test_ctx["SessionLocal"]() as db:
        seed(db, state="RUNNING")
        reservation = db.get(QuotaReservation, "Q-guest")
        reservation.job_id = "J"
        db.add(AnalysisJob(id="J", investigation_id="INV-guest", owner_uid="guest",
            status="RUNNING", heartbeat_at=datetime.now(timezone.utc)-timedelta(hours=1)))
        db.commit()
        assert recover_stale_jobs(db) == 1
        db.refresh(reservation)
        assert reservation.status == "FAILED"

def test_cleanup_refuses_converted_identity(test_ctx, monkeypatch):
    monkeypatch.setattr("app.services.cleanup_service._verify_cleanup_identity", lambda uid: False)
    with test_ctx["SessionLocal"]() as db:
        seed(db)
        result = cleanup_guest_workspace(db, "guest", reason="USER_DELETED")
        assert result["status"] == "PARTIAL_FAILURE"
        assert db.get(Investigation, "INV-guest") is not None

def test_expired_worker_cannot_publish(test_ctx, monkeypatch):
    from app.services.analysis_job_service import _execute
    with test_ctx["SessionLocal"]() as db:
        seed(db, state="RUNNING")
        db.get(QuotaReservation, "Q-guest").job_id = "J"
        db.add(AnalysisJob(id="J", investigation_id="INV-guest", owner_uid="guest",
            status="RUNNING", stage="STARTING"))
        db.commit()
    def lost_lease(db, investigation, **kwargs):
        investigation.title = "Unpublished changes"
        with test_ctx["SessionLocal"]() as other_db:
            other_db.query(AnalysisJob).filter_by(id="J").update({"status": "FAILED"})
            other_db.commit()
        return {"ran_at": datetime.now(timezone.utc)}
    monkeypatch.setattr("app.services.analysis_job_service.run_investigation_analysis", lost_lease)
    with pytest.raises(RuntimeError, match="lost its lease"):
        _execute(test_ctx["SessionLocal"], "J")
    with test_ctx["SessionLocal"]() as db:
        assert db.get(Investigation, "INV-guest").title == "Test case"
        assert db.get(AnalysisJob, "J").status == "FAILED"


def test_cleanup_skips_active_workspace_operation(test_ctx):
    from app.models.entities import WorkspaceOperation
    with test_ctx["SessionLocal"]() as db:
        seed(db)
        db.add(
            WorkspaceOperation(
                id="WOP-ACTIVE",
                owner_uid="guest",
                investigation_id="INV-guest",
                op_type="UPLOAD",
                expires_at=datetime.now(timezone.utc) + timedelta(minutes=5),
            )
        )
        db.commit()
        res = cleanup_guest_workspace(db, "guest", reason="USER_DELETED")
        assert res["status"] == "SKIPPED_ACTIVE_OPERATION"
        assert db.get(Investigation, "INV-guest") is not None


def test_cleanup_protects_converted_guest_workspace(test_ctx, monkeypatch):
    from app.models.entities import WorkspaceMember
    guest_uid = "cccccccc-cccc-cccc-cccc-cccccccccccc"
    with test_ctx["SessionLocal"]() as db:
        db.add(GuestWorkspace(uid=guest_uid, status="ACTIVE",
                              expires_at=datetime.now(timezone.utc) + timedelta(hours=1)))
        db.add(Investigation(id="INV-conv", owner_uid=guest_uid, title="Converted case"))
        db.add(WorkspaceMember(uid=guest_uid, email="converted@example.com", is_active=True))
        db.commit()

    # Non-anonymous login transitions GuestWorkspace to CONVERTED automatically
    perm_token = test_ctx["make_token"](sub=guest_uid, is_anonymous=False, email="converted@example.com")
    r = test_ctx["make_client"](perm_token).get("/api/auth/session")
    assert r.status_code == 200
    assert r.json()["account_type"] == "investigator"

    with test_ctx["SessionLocal"]() as db:
        assert db.get(GuestWorkspace, guest_uid).status == "CONVERTED"
        with pytest.raises(ValueError, match="protected or permanent"):
            cleanup_guest_workspace(db, guest_uid, reason="USER_DELETED")


def test_auth_user_deletion_requires_explicit_interlock(test_ctx, monkeypatch):
    from app.services.cleanup_service import _delete_supabase_anonymous_user, _is_strictly_anonymous_auth_user
    monkeypatch.setattr(settings, "supabase_service_role_key", "sb_secret_test")
    monkeypatch.setattr(settings, "allow_auth_user_deletion", False)

    assert _delete_supabase_anonymous_user("guest-uid") is False
    assert _is_strictly_anonymous_auth_user({"is_anonymous": True, "email": "", "phone": "", "identities": []}) is True
    assert _is_strictly_anonymous_auth_user({"is_anonymous": True, "email": "real@example.com"}) is False
    assert _is_strictly_anonymous_auth_user({"is_anonymous": True, "identities": [{"provider": "email"}]}) is False
    assert _is_strictly_anonymous_auth_user({"is_anonymous": False}) is False


def test_interactive_ml_caching_and_readonly_access_after_quota(test_ctx, monkeypatch):
    guest = test_ctx["make_client"](test_ctx["make_token"](sub="dddddddd-dddd-dddd-dddd-dddddddddddd", is_anonymous=True))
    inv_id = guest.post("/api/investigations", json={"title": "Interactive Cache Case"}).json()["id"]
    guest.post(
        "/api/evidence/upload",
        data={"investigation_id": inv_id},
        files=[
            ("files", ("log1.txt", b"2026-03-14T10:00:00Z Alice login from 203.0.113.10 for TXN-100\n", "text/plain")),
            ("files", ("log2.txt", b"2026-03-14T10:05:00Z Bob confirmed TXN-100 transfer\n", "text/plain")),
        ],
    )
    assert guest.post(f"/api/analysis/{inv_id}/run").status_code == 200

    # Exhaust analysis quota and pause guest ML — read-only exploration must still succeed
    monkeypatch.setattr(settings, "guest_ml_enabled", False)
    assert guest.post(f"/api/analysis/{inv_id}/run").status_code == 503
    assert guest.post(f"/api/gaps/{inv_id}/refresh").status_code == 503
    assert guest.post(f"/api/narrative/{inv_id}/regenerate").status_code == 503

    calls = {"timeline_ml": 0, "nl_ml": 0, "sem_ml": 0, "readiness_ml": 0}
    orig_tl = __import__("app.api.timeline", fromlist=["build_advanced_timeline_insights"]).build_advanced_timeline_insights
    orig_nl = __import__("app.api.intelligence", fromlist=["execute_natural_language_search"]).execute_natural_language_search
    orig_sem = __import__("app.api.analysis", fromlist=["search_records"]).search_records
    orig_rdy = __import__("app.api.intelligence", fromlist=["compute_readiness_assessment"]).compute_readiness_assessment

    def wrap_tl(*a, **kw):
        calls["timeline_ml"] += 1
        return orig_tl(*a, **kw)

    def wrap_nl(*a, **kw):
        calls["nl_ml"] += 1
        return orig_nl(*a, **kw)

    def wrap_sem(*a, **kw):
        calls["sem_ml"] += 1
        return orig_sem(*a, **kw)

    def wrap_rdy(*a, **kw):
        calls["readiness_ml"] += 1
        return orig_rdy(*a, **kw)

    monkeypatch.setattr("app.api.timeline.build_advanced_timeline_insights", wrap_tl)
    monkeypatch.setattr("app.api.intelligence.execute_natural_language_search", wrap_nl)
    monkeypatch.setattr("app.api.analysis.search_records", wrap_sem)
    monkeypatch.setattr("app.api.intelligence.compute_readiness_assessment", wrap_rdy)

    # Repeated timeline GET hits cache after first run
    assert guest.get(f"/api/timeline/{inv_id}").status_code == 200
    assert guest.get(f"/api/timeline/{inv_id}").status_code == 200
    assert calls["timeline_ml"] == 1

    # Repeated NL search GET hits cache after first run
    assert guest.get(f"/api/search/{inv_id}/nl", params={"q": "TXN-100 transfer"}).status_code == 200
    assert guest.get(f"/api/search/{inv_id}/nl", params={"q": "TXN-100 transfer"}).status_code == 200
    assert calls["nl_ml"] == 1

    # Repeated semantic search GET hits cache after first run
    assert guest.get(f"/api/analysis/{inv_id}/search", params={"q": "TXN-100", "mode": "hybrid"}).status_code == 200
    assert guest.get(f"/api/analysis/{inv_id}/search", params={"q": "TXN-100", "mode": "hybrid"}).status_code == 200
    assert calls["sem_ml"] == 1

    # Overlong query rejected cleanly
    assert guest.get(f"/api/search/{inv_id}/nl", params={"q": "a" * 300}).status_code == 422
    assert guest.get(f"/api/analysis/{inv_id}/search", params={"q": "a" * 300}).status_code == 422

    # Repeated readiness GET returns persisted row without recomputing
    assert guest.get(f"/api/readiness/{inv_id}").status_code == 200
    assert guest.get(f"/api/readiness/{inv_id}").status_code == 200
    assert calls["readiness_ml"] == 0


def test_replica_local_cleanup_preserves_active_and_local_only_files(test_ctx, monkeypatch):
    import os
    from pathlib import Path
    from app.models.entities import EvidenceFile
    from app.services.local_file_cleanup_service import sweep_replica_local_files
    from app.services.storage_service import sanitize_owner_segment

    uid = "eeeeeeee-eeee-eeee-eeee-eeeeeeeeeeee"
    owner_seg = sanitize_owner_segment(uid)
    orig_dir = settings.originals_dir / owner_seg / "INV-LOC"
    work_dir = settings.working_dir / owner_seg / "INV-LOC"
    stage_dir = settings.archive_staging_dir / owner_seg / "old_stage"
    orig_dir.mkdir(parents=True, exist_ok=True)
    work_dir.mkdir(parents=True, exist_ok=True)
    stage_dir.mkdir(parents=True, exist_ok=True)
    settings.reports_dir.mkdir(parents=True, exist_ok=True)

    cloud_backed = orig_dir / "cloud.txt"
    cloud_backed.write_text("backed-up")
    local_only = orig_dir / "local_only.txt"
    local_only.write_text("only-local")
    old_report = settings.reports_dir / "TraceMind_Report_INV-LOC_20200101_000000_000001.pdf"
    old_report.write_bytes(b"%PDF-1.4")

    old_ts = (datetime.now(timezone.utc) - timedelta(hours=5)).timestamp()
    for p in (cloud_backed, local_only, stage_dir, old_report):
        os.utime(p, (old_ts, old_ts))

    with test_ctx["SessionLocal"]() as db:
        db.add(Investigation(id="INV-LOC", owner_uid=uid, title="Local Sweep"))
        db.flush()
        db.add(EvidenceFile(
            id="EVD-C", owner_uid=uid, investigation_id="INV-LOC", original_filename="cloud.txt",
            file_format="TXT", mime_type="text/plain", file_size=9, sha256_hash="a" * 64,
            original_path=str(cloud_backed), working_path=str(work_dir / "cloud.txt"),
            cloud_storage_path=f"supabase://tracemind-evidence/originals/{owner_seg}/INV-LOC/cloud.txt",
            processing_status="PROCESSED",
        ))
        db.add(EvidenceFile(
            id="EVD-L", owner_uid=uid, investigation_id="INV-LOC", original_filename="local_only.txt",
            file_format="TXT", mime_type="text/plain", file_size=10, sha256_hash="b" * 64,
            original_path=str(local_only), working_path=str(work_dir / "local_only.txt"),
            cloud_storage_path=None, processing_status="PROCESSED",
        ))
        db.commit()

        monkeypatch.setattr(settings, "supabase_service_role_key", "sb_secret_test")
        monkeypatch.setattr(settings, "object_storage_provider", "supabase")
        stats = sweep_replica_local_files(db)
        assert stats["staging_dirs_removed"] == 1
        assert stats["reports_removed"] == 1
        assert stats["cached_evidence_files_removed"] == 1
        assert not cloud_backed.exists()
        assert local_only.exists()  # Never remove local-only evidence without durable cloud copy
        assert not stage_dir.exists()
        assert not old_report.exists()


def test_security_headers_and_cors_wildcard_rejection(test_ctx):
    r = test_ctx["client"].get("/api/health")
    assert r.status_code == 200
    assert r.headers.get("X-Content-Type-Options") == "nosniff"
    assert r.headers.get("X-Frame-Options") == "DENY"
    assert r.headers.get("Referrer-Policy") == "no-referrer"
    assert r.headers.get("Cache-Control") == "no-store"

    orig = settings.cors_origins
    try:
        settings.cors_origins = "*, https://tracemindai-cyan.vercel.app"
        assert "*" not in settings.cors_origin_list
        assert "https://tracemindai-cyan.vercel.app" in settings.cors_origin_list
    finally:
        settings.cors_origins = orig


def test_emergency_analysis_accepting_jobs_switch(test_ctx, monkeypatch):
    guest = test_ctx["make_client"](test_ctx["make_token"](sub="ffffffff-ffff-ffff-ffff-ffffffffffff", is_anonymous=True))
    inv_id = guest.post("/api/investigations", json={"title": "Switch Case"}).json()["id"]
    guest.post(
        "/api/evidence/upload",
        data={"investigation_id": inv_id},
        files=[("files", ("s.txt", b"2026-03-14T10:00:00Z event\n", "text/plain"))],
    )
    monkeypatch.setattr(settings, "analysis_accepting_jobs", False)
    assert guest.post(f"/api/analysis/{inv_id}/jobs").status_code == 503
    assert guest.post(f"/api/analysis/{inv_id}/run").status_code == 503


def test_failed_upload_does_not_leak_upload_quota(test_ctx, monkeypatch):
    uid = "12121212-1212-1212-1212-121212121212"
    guest = test_ctx["make_client"](test_ctx["make_token"](sub=uid, is_anonymous=True))
    inv_id = guest.post("/api/investigations", json={"title": "Quota Check"}).json()["id"]
    monkeypatch.setattr(settings, "guest_max_total_storage_mb", 1)
    big = b"2026-03-14T10:00:00Z " + b"z" * (2 * 1024 * 1024)
    assert guest.post(
        "/api/evidence/upload",
        data={"investigation_id": inv_id},
        files=[("files", ("too_big.txt", big, "text/plain"))],
    ).status_code == 413
    with test_ctx["SessionLocal"]() as db:
        assert db.query(QuotaReservation).filter_by(owner_uid=uid, resource_type="UPLOAD").count() == 0


def test_delete_investigation_removes_disk_files_and_reports(test_ctx):
    uid = "34343434-3434-3434-3434-343434343434"
    guest = test_ctx["make_client"](test_ctx["make_token"](sub=uid, is_anonymous=True))
    inv_id = guest.post("/api/investigations", json={"title": "Delete Me"}).json()["id"]
    guest.post(
        "/api/evidence/upload",
        data={"investigation_id": inv_id},
        files=[("files", ("del.txt", b"2026-03-14T10:00:00Z delete me\n", "text/plain"))],
    )
    from app.models.entities import EvidenceFile
    with test_ctx["SessionLocal"]() as db:
        ev = db.query(EvidenceFile).filter_by(investigation_id=inv_id).one()
        orig_p = ev.original_path
        work_p = ev.working_path
    assert guest.post(f"/api/reports/{inv_id}/generate").status_code == 200
    assert list(settings.reports_dir.glob(f"TraceMind_Report_{inv_id}_*.pdf"))
    assert guest.delete(f"/api/investigations/{inv_id}").status_code == 204
    from pathlib import Path
    assert not Path(orig_p).exists()
    assert not Path(work_p).exists()
    assert not list(settings.reports_dir.glob(f"TraceMind_Report_{inv_id}_*.pdf"))


def test_early_lease_loss_aborts_analysis_worker(test_ctx, monkeypatch):
    from app.services.analysis_job_service import LeaseLostError, _execute
    with test_ctx["SessionLocal"]() as db:
        seed(db, uid="early", state="RUNNING")
        db.get(QuotaReservation, "Q-early").job_id = "J-early"
        db.add(AnalysisJob(
            id="J-early", investigation_id="INV-early", owner_uid="early",
            status="RUNNING", stage="STARTING",
        ))
        db.commit()

    def aborting_pipeline(db, investigation, progress_callback=None, **kwargs):
        db.query(AnalysisJob).filter_by(id="J-early").update({"status": "FAILED", "stage": "STALE_RECOVERED"})
        db.commit()
        if progress_callback:
            progress_callback("EXTRACTING_ENTITIES")
        raise AssertionError("Worker should have aborted via LeaseLostError")

    monkeypatch.setattr("app.services.analysis_job_service.run_investigation_analysis", aborting_pipeline)
    with pytest.raises(LeaseLostError):
        _execute(test_ctx["SessionLocal"], "J-early")
    with test_ctx["SessionLocal"]() as db:
        assert db.get(AnalysisJob, "J-early").stage == "STALE_RECOVERED"
