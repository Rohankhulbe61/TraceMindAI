"""Comprehensive security, provenance, storage, and failure tests for ZIP Evidence Archive Import."""

from datetime import datetime, timedelta, timezone
import hashlib
import io
import os
from pathlib import Path
import shutil
import stat
import tempfile
from urllib import error as url_error
from urllib import request as url_request
import zipfile

from docx import Document
from fastapi.testclient import TestClient
import pymupdf as fitz
import pytest

from app.config import settings
from app.models.entities import ArchiveStagingSession
from app.services import storage_service
from tests.test_production_persistence import _install_mock_cloud_storage, _make_isolated_client


def _make_pdf_bytes(text: str) -> bytes:
    doc = fitz.open()
    page = doc.new_page()
    page.insert_text((72, 72), text)
    out = doc.tobytes()
    doc.close()
    return out


def _make_docx_bytes(text: str) -> bytes:
    doc = Document()
    doc.add_paragraph(text)
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def _make_zip_bytes(entries: list[tuple[str, bytes]], *, extra_setup=None) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, data in entries:
            zi = zipfile.ZipInfo(name)
            if extra_setup:
                extra_setup(zi, name, zf, data)
            else:
                zf.writestr(zi, data)
    return buf.getvalue()


def _create_case(client: TestClient, inv_id: str = "TM-ZIP-01") -> str:
    res = client.post(
        "/api/investigations",
        json={"investigation_id": inv_id, "title": "ZIP Archive Import Test Case", "description": "Archive testing"},
    )
    assert res.status_code == 201, res.text
    return res.json()["id"]


def test_valid_zip_all_formats_nested_dirs_provenance_and_analysis(test_ctx):
    client = test_ctx["client"]
    inv_id = _create_case(client, "TM-ZIP-ALL")

    pdf_b = _make_pdf_bytes("IT Security Advisory: Suspicious login from 103.45.67.89 at 2026-12-10T09:23:00Z.")
    eml_b = (
        b"From: support@corp-security.example\r\n"
        b"To: arjun.mehta@corp.example\r\n"
        b"Subject: Verification Notice\r\n"
        b"Date: Thu, 10 Dec 2026 09:14:00 +0000\r\n\r\n"
        b"Please verify your corporate mailbox credentials.\r\n"
    )
    txt_b = b"2026-12-10T09:35:00Z Arjun Mehta statement: I did not authorise login from 103.45.67.89.\n"
    csv_b = (
        b"timestamp,user,ip,location,action,status\n"
        b"2026-12-10T08:55:00Z,arjun.mehta,192.168.1.15,Delhi Office,Login,Success\n"
        b"2026-12-10T09:23:00Z,arjun.mehta,103.45.67.89,Unknown External,Login,Success\n"
    )
    docx_b = _make_docx_bytes("2026-12-10T09:42:00Z Helpdesk confirmed Arjun Mehta reset password from 192.168.1.15.")

    zip_b = _make_zip_bytes(
        [
            ("reports/incident.pdf", pdf_b),
            ("comms/email_01.eml", eml_b),
            ("statements/nested/arjun_statement.txt", txt_b),
            ("logs/auth_logs.csv", csv_b),
            ("notes/helpdesk_note.docx", docx_b),
        ]
    )
    zip_sha = hashlib.sha256(zip_b).hexdigest()

    prev = client.post(
        "/api/evidence/archive/preview",
        data={"investigation_id": inv_id},
        files={"file": ("case_bundle.zip", zip_b, "application/zip")},
    )
    assert prev.status_code == 200, prev.text
    pjson = prev.json()
    assert pjson["can_import"] is True
    assert pjson["detected_files"] == 5
    assert pjson["supported_files"] == 5
    assert pjson["archive_sha256"] == zip_sha

    imp = client.post(
        "/api/evidence/archive/import",
        json={"investigation_id": inv_id, "preview_token": pjson["preview_token"]},
    )
    assert imp.status_code == 201, imp.text
    ijson = imp.json()
    assert ijson["imported_count"] == 5
    assert ijson["failed_count"] == 0

    archive_ev = ijson["archive_evidence"]
    assert archive_ev["file_format"] == "ZIP"
    assert archive_ev["is_archive_container"] is True
    assert archive_ev["sha256_hash"] == zip_sha
    assert archive_ev["record_count"] == 0

    children = ijson["extracted_evidence"]
    assert len(children) == 5
    rel_paths = {c["archive_relative_path"] for c in children}
    assert rel_paths == {
        "reports/incident.pdf",
        "comms/email_01.eml",
        "statements/nested/arjun_statement.txt",
        "logs/auth_logs.csv",
        "notes/helpdesk_note.docx",
    }
    for child in children:
        assert child["parent_archive_id"] == archive_ev["id"]
        assert child["parent_archive_sha256"] == zip_sha
        assert child["extracted_at"] is not None
        assert child["is_archive_container"] is False
        assert child["record_count"] >= 1

    # Verify full analysis pipeline analyzes ONLY extracted evidence (never the ZIP binary)
    run_res = client.post(f"/api/analysis/{inv_id}/run")
    assert run_res.status_code == 200, run_res.text
    graph = client.get(f"/api/analysis/{inv_id}/graph").json()
    graph_node_ids = {n["data"].get("evidence_id") for n in graph["nodes"] if n.get("category") == "Evidence file"}
    assert archive_ev["id"] not in graph_node_ids
    assert {c["id"] for c in children}.issubset(graph_node_ids)

    # Verify downstream engines all function cleanly
    assert client.get(f"/api/timeline/{inv_id}").status_code == 200
    assert client.get(f"/api/consistency/{inv_id}").status_code == 200
    assert client.get(f"/api/verification/{inv_id}").status_code == 200
    assert client.get(f"/api/entity-resolution/{inv_id}").status_code == 200
    assert client.get(f"/api/gaps/{inv_id}").status_code == 200
    assert client.get(f"/api/narrative/{inv_id}").status_code == 200
    assert client.get(f"/api/readiness/{inv_id}").status_code == 200

    # Provenance preserves archive-to-extracted linkage
    prov = client.get(f"/api/provenance/{inv_id}").json()
    actions = {e["action_type"] for e in prov["events"]}
    assert {"ARCHIVE_UPLOADED", "ARCHIVE_EXTRACTED", "EXTRACTED_FROM_ARCHIVE", "SHA256_RECORDED"}.issubset(actions)

    # Deleting archive container preserves extracted evidence + provenance references
    del_arch = client.delete(f"/api/evidence/{archive_ev['id']}")
    assert del_arch.status_code == 204
    remaining = client.get("/api/evidence", params={"investigation_id": inv_id}).json()
    assert len(remaining) == 5
    assert all(ev["parent_archive_id"] == archive_ev["id"] for ev in remaining)
    assert all(ev["metadata_json"].get("parent_archive_deleted") is True for ev in remaining)

    # Deleting an extracted child preserves provenance timeline events
    first_child_id = remaining[0]["id"]
    assert client.delete(f"/api/evidence/{first_child_id}").status_code == 204
    prov_after = client.get(f"/api/provenance/{inv_id}").json()
    after_actions = {e["action_type"] for e in prov_after["events"]}
    assert "ARCHIVE_CONTAINER_DELETED" in after_actions
    assert "EVIDENCE_DELETED" in after_actions


def test_corrupt_and_empty_zip_rejected(test_ctx):
    client = test_ctx["client"]
    inv_id = _create_case(client, "TM-ZIP-BAD")

    # Corrupt ZIP
    corrupt = client.post(
        "/api/evidence/archive/preview",
        data={"investigation_id": inv_id},
        files={"file": ("corrupt.zip", b"PK\x03\x04not_a_real_zip_body", "application/zip")},
    )
    assert corrupt.status_code == 400

    # Empty ZIP
    empty_zip = _make_zip_bytes([])
    empty_res = client.post(
        "/api/evidence/archive/preview",
        data={"investigation_id": inv_id},
        files={"file": ("empty.zip", empty_zip, "application/zip")},
    )
    assert empty_res.status_code == 400


def test_security_traversal_symlink_nested_encrypted_and_disguised_files(test_ctx):
    client = test_ctx["client"]
    inv_id = _create_case(client, "TM-ZIP-SEC")

    inner_zip = _make_zip_bytes([("secret.txt", b"nested archive payload")])
    fake_pdf = b"MZ\x90\x00not_a_pdf_executable"
    good_txt = b"2026-12-10T09:15:00Z Valid line inside mixed archive.\n"

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("../../etc/passwd.txt", b"traversal")
        zf.writestr("/abs/path.txt", b"abs_traversal")
        zf.writestr("C:\\Windows\\system.txt", b"drive_traversal")
        zf.writestr("photo.jpg", b"\xff\xd8\xff\xe0jpeg")
        zf.writestr("nested.zip", inner_zip)
        zf.writestr("disguised_nested.docx", inner_zip)  # ZIP disguised as .docx
        zf.writestr("malware.pdf", fake_pdf)  # MZ executable disguised as .pdf
        sym = zipfile.ZipInfo("link_to_secret.txt")
        sym.create_system = 3
        sym.external_attr = (stat.S_IFLNK | 0o777) << 16
        zf.writestr(sym, b"/etc/shadow")
        zf.writestr("logs/valid.txt", good_txt)

    prev = client.post(
        "/api/evidence/archive/preview",
        data={"investigation_id": inv_id},
        files={"file": ("mixed_security.zip", buf.getvalue(), "application/zip")},
    )
    assert prev.status_code == 200, prev.text
    p = prev.json()
    assert p["supported_files"] == 1
    assert p["unsupported_files"] == 1  # photo.jpg
    assert p["rejected_files"] == 7  # 3 traversal + nested.zip + disguised_nested.docx + malware.pdf + symlink
    by_name = {e["filename"]: e for e in p["entries"]}
    assert by_name["photo.jpg"]["validation_status"] == "SKIPPED"
    assert by_name["nested.zip"]["validation_status"] == "REJECTED"
    assert by_name["disguised_nested.docx"]["validation_status"] == "REJECTED"
    assert by_name["malware.pdf"]["validation_status"] == "REJECTED"
    assert by_name["link_to_secret.txt"]["validation_status"] == "REJECTED"

    # Encrypted-only ZIP (flip general-purpose bit 0 in local & central directory headers since ZipFile.writestr resets flag_bits)
    enc_raw = bytearray(_make_zip_bytes([("secret.txt", b"encrypted_stub")]))
    lfh_idx = enc_raw.find(b"PK\x03\x04")
    cdh_idx = enc_raw.find(b"PK\x01\x02")
    assert lfh_idx != -1 and cdh_idx != -1
    enc_raw[lfh_idx + 6] |= 0x01
    enc_raw[cdh_idx + 8] |= 0x01
    enc_prev = client.post(
        "/api/evidence/archive/preview",
        data={"investigation_id": inv_id},
        files={"file": ("encrypted.zip", bytes(enc_raw), "application/zip")},
    )
    assert enc_prev.status_code == 200
    ep = enc_prev.json()
    assert ep["has_encrypted_entries"] is True
    assert ep["can_import"] is False

    enc_imp = client.post(
        "/api/evidence/archive/import",
        json={"investigation_id": inv_id, "preview_token": ep["preview_token"]},
    )
    assert enc_imp.status_code in {400, 404}


def test_zip_bomb_limits_and_temp_cleanup(test_ctx, monkeypatch):
    client = test_ctx["client"]
    inv_id = _create_case(client, "TM-ZIP-BOMB")

    monkeypatch.setattr(settings, "max_archive_uncompressed_mb", 1)
    monkeypatch.setattr(settings, "max_archive_compression_ratio", 20.0)

    # Highly compressible 1.5 MB repetitive text -> compresses tiny (<5KB), ratio > 20x & > 1MB
    bomb_bytes = b"A" * (1600 * 1024)
    bomb_zip = _make_zip_bytes([("huge.txt", bomb_bytes)])

    before_tmp = {p.name for p in Path(tempfile.gettempdir()).glob("tm_zip_*")}
    res = client.post(
        "/api/evidence/archive/preview",
        data={"investigation_id": inv_id},
        files={"file": ("bomb.zip", bomb_zip, "application/zip")},
    )
    assert res.status_code == 400
    assert "ZIP bomb" in res.json()["detail"]
    after_tmp = {p.name for p in Path(tempfile.gettempdir()).glob("tm_zip_*")}
    assert after_tmp == before_tmp  # Zero leaked temporary extraction dirs

    # File count limit enforcement
    monkeypatch.setattr(settings, "max_archive_file_count", 3)
    many_zip = _make_zip_bytes([(f"f{i}.txt", f"line {i}\n".encode()) for i in range(5)])
    res_many = client.post(
        "/api/evidence/archive/preview",
        data={"investigation_id": inv_id},
        files={"file": ("many.zip", many_zip, "application/zip")},
    )
    assert res_many.status_code == 400


def test_duplicate_sha256_detection_inside_zip_and_against_existing(test_ctx):
    client = test_ctx["client"]
    inv_id = _create_case(client, "TM-ZIP-DUP")

    existing_txt = b"2026-12-10T09:00:00Z Already uploaded individually.\n"
    up = client.post(
        "/api/evidence/upload",
        data={"investigation_id": inv_id},
        files=[("files", ("existing.txt", existing_txt, "text/plain"))],
    )
    assert up.status_code == 201
    existing_id = up.json()[0]["id"]

    fresh_txt = b"2026-12-10T09:05:00Z Brand new file inside archive.\n"
    dup_zip = _make_zip_bytes(
        [
            ("copy_of_existing.txt", existing_txt),
            ("folder_a/fresh.txt", fresh_txt),
            ("folder_b/fresh_copy.txt", fresh_txt),
        ]
    )
    prev = client.post(
        "/api/evidence/archive/preview",
        data={"investigation_id": inv_id},
        files={"file": ("dups.zip", dup_zip, "application/zip")},
    )
    assert prev.status_code == 200
    p = prev.json()
    assert p["supported_files"] == 1
    assert p["duplicate_files"] == 2
    by_path = {e["archive_path"]: e for e in p["entries"]}
    assert by_path["copy_of_existing.txt"]["duplicate_evidence_id"] == existing_id
    assert by_path["folder_b/fresh_copy.txt"]["validation_status"] == "DUPLICATE"


def test_partial_storage_failure_db_rollback_and_supabase_roundtrip(tmp_path, monkeypatch):
    from tests.conftest import TEST_INVESTIGATOR_UID, TEST_JWT_SECRET, make_supabase_token

    buckets, objects, _ = _install_mock_cloud_storage(monkeypatch, expected_supabase_key="sb_secret_live_style_key")
    db_file = tmp_path / "zip_cloud.db"
    upload_dir = tmp_path / "zip_uploads"

    monkeypatch.setattr(settings, "db_url", f"sqlite:///{db_file.as_posix()}")
    monkeypatch.setattr(settings, "upload_dir", str(upload_dir))
    monkeypatch.setattr(settings, "object_storage_provider", "supabase")
    monkeypatch.setattr(settings, "supabase_url", "https://mock-proj.supabase.co")
    monkeypatch.setattr(settings, "supabase_service_role_key", "sb_secret_live_style_key")
    monkeypatch.setattr(settings, "supabase_storage_bucket", "tracemind-evidence")
    monkeypatch.setattr(settings, "supabase_jwt_secret", TEST_JWT_SECRET)
    monkeypatch.setattr(settings, "allowed_user_ids", TEST_INVESTIGATOR_UID)
    auth_hdrs = {
        "Authorization": f"Bearer {make_supabase_token(sub=TEST_INVESTIGATOR_UID, issuer='https://mock-proj.supabase.co/auth/v1')}"
    }

    # 1. Partial storage failure: 2nd extracted file upload fails, 1st succeeds cleanly without orphan objects
    eng1, app1 = _make_isolated_client(db_file)
    try:
        with TestClient(app1, headers=auth_hdrs) as client:
            inv_id = _create_case(client, "TM-ZIP-CLOUD1")
            f1 = b"2026-12-10T09:00:00Z First valid evidence file.\n"
            f2 = b"2026-12-10T09:01:00Z Second file fails during upload.\n"
            zb = _make_zip_bytes([("a_first.txt", f1), ("b_second.txt", f2)])

            p = client.post(
                "/api/evidence/archive/preview",
                data={"investigation_id": inv_id},
                files={"file": ("partial.zip", zb, "application/zip")},
            ).json()

            orig_store = storage_service.store_object_bytes

            def fail_on_second(key: str, raw_bytes: bytes, content_type: str):
                if "b_second.txt" in key:
                    raise RuntimeError("Simulated Supabase transient failure")
                return orig_store(key, raw_bytes, content_type)

            monkeypatch.setattr("app.services.ingestion_service.store_object_bytes", fail_on_second, raising=False)
            monkeypatch.setattr(storage_service, "store_object_bytes", fail_on_second)

            imp = client.post(
                "/api/evidence/archive/import",
                json={"investigation_id": inv_id, "preview_token": p["preview_token"], "storage_mode": "CLOUD"},
            )
            assert imp.status_code == 201, imp.text
            res = imp.json()
            assert res["imported_count"] == 1
            assert res["failed_count"] == 1
            assert res["retryable"] is True
            assert res["failed_items"][0]["archive_path"] == "b_second.txt"
            assert not any("b_second.txt" in k for k in objects.keys())
            assert buckets["tracemind-evidence"]["public"] is False

            # Restore real storage mock and verify cold-start SHA-256 verification + download on surviving child & ZIP
            monkeypatch.setattr(storage_service, "store_object_bytes", orig_store)
            child_ev = res["extracted_evidence"][0]
            arch_ev = res["archive_evidence"]
            shutil.rmtree(upload_dir, ignore_errors=True)
            settings.originals_dir.mkdir(parents=True, exist_ok=True)
            settings.working_dir.mkdir(parents=True, exist_ok=True)
            settings.reports_dir.mkdir(parents=True, exist_ok=True)

            assert client.get(f"/api/evidence/{child_ev['id']}/integrity").json()["integrity_verified"] is True
            assert client.get(f"/api/evidence/{arch_ev['id']}/integrity").json()["integrity_verified"] is True
            assert client.get(f"/api/evidence/{child_ev['id']}/download").content == f1
    finally:
        app1.dependency_overrides.clear()
        eng1.dispose()

    # 2. Database failure during commit rolls back DB AND cleans up uploaded cloud objects
    objects_before_fail = dict(objects)
    eng2, app2 = _make_isolated_client(db_file)
    try:
        with TestClient(app2, headers=auth_hdrs) as client:
            inv_id2 = _create_case(client, "TM-ZIP-DBFAIL")
            zb2 = _make_zip_bytes([("doc.txt", b"2026-12-10T09:10:00Z DB failure test.\n")])
            p2 = client.post(
                "/api/evidence/archive/preview",
                data={"investigation_id": inv_id2},
                files={"file": ("dbfail.zip", zb2, "application/zip")},
            ).json()

            import app.services.archive_service as arch_mod
            orig_import = arch_mod.import_zip_archive

            # Force DB failure right when provenance records are written cleanly inside Session
            from sqlalchemy.orm import Session as SASession
            orig_commit = SASession.commit

            def boom_commit(self):
                # Allow the pre-flight workspace operation lease commit so we exercise
                # import_zip_archive's own DB commit failure and cloud-object rollback.
                if any(type(obj).__name__ == "WorkspaceOperation" for obj in self.new):
                    return orig_commit(self)
                raise RuntimeError("Simulated PostgreSQL commit outage")

            monkeypatch.setattr(SASession, "commit", boom_commit)
            fail_res = client.post(
                "/api/evidence/archive/import",
                json={"investigation_id": inv_id2, "preview_token": p2["preview_token"], "storage_mode": "CLOUD"},
            )
            monkeypatch.setattr(SASession, "commit", orig_commit)
            assert fail_res.status_code == 500
            assert client.get("/api/evidence", params={"investigation_id": inv_id2}).json() == []
            # Zero orphaned registered originals/working objects remain after DB commit failure
            assert not any(
                ("/originals/" in k or "/working/" in k) and ("dbfail.zip" in k or "doc.txt" in k)
                for k in objects.keys()
            )
            assert set(objects.keys()) >= set(objects_before_fail.keys())

            # Recoverable DB outage: retrying import with preserved staging completes cleanly & removes staging object
            retry_res = client.post(
                "/api/evidence/archive/import",
                json={"investigation_id": inv_id2, "preview_token": p2["preview_token"], "storage_mode": "CLOUD"},
            )
            assert retry_res.status_code == 201, retry_res.text
            assert not any("staging_archives/" in k and f"/{inv_id2}/" in k for k in objects.keys())
            assert len(client.get("/api/evidence", params={"investigation_id": inv_id2}).json()) == 2
            _ = orig_import
    finally:
        app2.dependency_overrides.clear()
        eng2.dispose()


def _make_incompressible_log_bytes(prefix: str, total_bytes: int) -> bytes:
    """Build valid UTF-8 text log bytes with random hex payloads so ZIP stays >4.5 MB compressed."""
    header = f"2026-12-10T09:15:00Z {prefix} Arjun Mehta logged session from 103.45.67.89\n".encode("utf-8")
    # Raw hex of urandom cannot be compressed below ~50%; target enough raw bytes for >2.6MB deflated each
    chunks = [header]
    raw_blob = os.urandom(total_bytes // 2).hex().encode("ascii")
    for idx in range(0, len(raw_blob), 120):
        chunks.append(raw_blob[idx : idx + 120] + b"\n")
    return b"".join(chunks)[:total_bytes]


def test_direct_supabase_upload_large_zip_over_vercel_limit_security_and_cleanup(tmp_path, monkeypatch):
    """End-to-end test of direct-to-Supabase signed upload (>4.5 MB ZIP), capability security, and TTL cleanup."""
    from tests.conftest import TEST_INVESTIGATOR_UID, TEST_JWT_SECRET, make_supabase_token

    buckets, objects, _ = _install_mock_cloud_storage(monkeypatch, expected_supabase_key="sb_secret_live_style_key")
    db_file = tmp_path / "direct_zip.db"
    upload_dir = tmp_path / "direct_uploads"

    monkeypatch.setattr(settings, "db_url", f"sqlite:///{db_file.as_posix()}")
    monkeypatch.setattr(settings, "upload_dir", str(upload_dir))
    monkeypatch.setattr(settings, "object_storage_provider", "supabase")
    monkeypatch.setattr(settings, "supabase_url", "https://mock-proj.supabase.co")
    monkeypatch.setattr(settings, "supabase_service_role_key", "sb_secret_live_style_key")
    monkeypatch.setattr(settings, "supabase_storage_bucket", "tracemind-evidence")
    monkeypatch.setattr(settings, "supabase_jwt_secret", TEST_JWT_SECRET)
    monkeypatch.setattr(settings, "allowed_user_ids", TEST_INVESTIGATOR_UID)
    auth_hdrs = {
        "Authorization": f"Bearer {make_supabase_token(sub=TEST_INVESTIGATOR_UID, issuer='https://mock-proj.supabase.co/auth/v1')}"
    }

    # Build a genuine > 5.0 MB compressed ZIP archive (> 4.5 MB Vercel Serverless body limit!)
    log_a = _make_incompressible_log_bytes("PART_A", 2_800_000)
    log_b = _make_incompressible_log_bytes("PART_B", 2_800_000)
    large_zip = _make_zip_bytes([("part_a/log_a.txt", log_a), ("part_b/log_b.txt", log_b)])
    vercel_body_limit = int(4.5 * 1024 * 1024)
    assert len(large_zip) > vercel_body_limit  # Must actually exceed Vercel's 4.5 MB limit
    large_zip_sha = hashlib.sha256(large_zip).hexdigest()

    eng, app = _make_isolated_client(db_file)
    try:
        with TestClient(app, headers=auth_hdrs) as client:
            inv_a = _create_case(client, "TM-DIRECT-A")
            inv_b = _create_case(client, "TM-DIRECT-B")

            # 1. Authorize direct upload session (small JSON payload, never exposes service role key)
            sess_res = client.post(
                "/api/evidence/archive/upload-session",
                json={
                    "investigation_id": inv_a,
                    "filename": "large_case_bundle.zip",
                    "file_size": len(large_zip),
                    "content_type": "application/zip",
                },
            )
            assert sess_res.status_code == 200, sess_res.text
            sess_data = sess_res.json()
            assert sess_data["upload_mode"] == "direct_supabase"
            signed_url = sess_data["upload_url"]
            staging_id = sess_data["staging_id"]
            assert signed_url and "token=" in signed_url
            assert "sb_secret_" not in signed_url
            assert buckets["tracemind-evidence"]["public"] is False

            # 2. Browser uploads >4.5 MB ZIP directly to signed Supabase URL (via storage_service.url_request.urlopen)
            put_req = url_request.Request(
                signed_url,
                data=large_zip,
                headers={"Content-Type": "application/zip"},
                method="PUT",
            )
            with storage_service.url_request.urlopen(put_req, timeout=30) as put_resp:
                assert put_resp.status == 200

            # Overwriting same signed staging path must fail (HTTP 409) and tampered token must fail (HTTP 403)
            with pytest.raises(url_error.HTTPError) as conflict_exc:
                storage_service.url_request.urlopen(put_req, timeout=10)
            assert conflict_exc.value.code == 409

            tampered_req = url_request.Request(
                signed_url + "_tampered",
                data=b"evil",
                headers={"Content-Type": "application/zip"},
                method="PUT",
            )
            with pytest.raises(url_error.HTTPError) as auth_exc:
                storage_service.url_request.urlopen(tampered_req, timeout=10)
            assert auth_exc.value.code == 403

            # 3. Cross-investigation security: Investigation B cannot preview or import Investigation A's staging_id
            wrong_prev = client.post(
                "/api/evidence/archive/preview-staged",
                json={"investigation_id": inv_b, "staging_id": staging_id},
            )
            assert wrong_prev.status_code == 403

            wrong_imp = client.post(
                "/api/evidence/archive/import",
                json={"investigation_id": inv_b, "preview_token": staging_id, "storage_mode": "CLOUD"},
            )
            assert wrong_imp.status_code == 403

            # 4. Preview from uploaded cloud object (small JSON request to FastAPI)
            prev_res = client.post(
                "/api/evidence/archive/preview-staged",
                json={"investigation_id": inv_a, "staging_id": staging_id},
            )
            assert prev_res.status_code == 200, prev_res.text
            pjson = prev_res.json()
            assert pjson["preview_token"] == staging_id
            assert pjson["archive_size"] == len(large_zip)
            assert pjson["archive_sha256"] == large_zip_sha
            assert pjson["supported_files"] == 2
            assert pjson["can_import"] is True

            # 5. Confirm import -> creates ZIP container + 2 extracted children + deletes staging object
            imp_res = client.post(
                "/api/evidence/archive/import",
                json={"investigation_id": inv_a, "preview_token": staging_id, "storage_mode": "CLOUD"},
            )
            assert imp_res.status_code == 201, imp_res.text
            ij = imp_res.json()
            assert ij["imported_count"] == 2
            arch_id = ij["archive_evidence"]["id"]
            assert ij["archive_evidence"]["sha256_hash"] == large_zip_sha
            assert any(staging_id in k for k in objects.keys())

            # Replay of already-imported staging_id must fail cleanly (409)
            replay = client.post(
                "/api/evidence/archive/import",
                json={"investigation_id": inv_a, "preview_token": staging_id, "storage_mode": "CLOUD"},
            )
            assert replay.status_code == 409

            # Wipe /tmp and verify SHA-256 integrity of >5MB archive + extracted children from cloud storage
            shutil.rmtree(upload_dir, ignore_errors=True)
            settings.originals_dir.mkdir(parents=True, exist_ok=True)
            settings.working_dir.mkdir(parents=True, exist_ok=True)
            settings.reports_dir.mkdir(parents=True, exist_ok=True)

            arch_integ = client.get(f"/api/evidence/{arch_id}/integrity").json()
            assert arch_integ["integrity_verified"] is True
            assert arch_integ["stored_sha256"] == large_zip_sha
            assert client.get(f"/api/evidence/{arch_id}/download").content == large_zip

            # 6. Cancellation retains the object until the signed capability expires
            cancel_sess = client.post(
                "/api/evidence/archive/upload-session",
                json={"investigation_id": inv_a, "filename": "cancel_me.zip", "file_size": 100},
            ).json()
            cancel_put = url_request.Request(
                cancel_sess["upload_url"],
                data=_make_zip_bytes([("c.txt", b"cancel test\n")]),
                headers={"Content-Type": "application/zip"},
                method="PUT",
            )
            with storage_service.url_request.urlopen(cancel_put, timeout=10):
                pass
            assert any(cancel_sess["staging_id"] in k for k in objects.keys())
            del_prev = client.delete(f"/api/evidence/archive/preview/{inv_a}/{cancel_sess['staging_id']}")
            assert del_prev.status_code == 204
            assert any(cancel_sess["staging_id"] in k for k in objects.keys())

            # 7. Expired upload capability returns 410 and cleans staging without harming registered evidence
            exp_sess = client.post(
                "/api/evidence/archive/upload-session",
                json={"investigation_id": inv_a, "filename": "expired.zip", "file_size": 100},
            ).json()
            exp_put = url_request.Request(
                exp_sess["upload_url"],
                data=_make_zip_bytes([("e.txt", b"expired payload\n")]),
                headers={"Content-Type": "application/zip"},
                method="PUT",
            )
            with storage_service.url_request.urlopen(exp_put, timeout=10):
                pass

            # Backdate expiration in DB to simulate expired capability & abandoned browser session
            from app.database import get_db as real_get_db
            db_gen = app.dependency_overrides[real_get_db]()
            db_sess = next(db_gen)
            try:
                row = db_sess.query(ArchiveStagingSession).filter(ArchiveStagingSession.id == exp_sess["staging_id"]).first()
                row.expires_at = datetime.now(timezone.utc) - timedelta(minutes=30)
                db_sess.commit()
            finally:
                db_sess.close()

            exp_prev = client.post(
                "/api/evidence/archive/preview-staged",
                json={"investigation_id": inv_a, "staging_id": exp_sess["staging_id"]},
            )
            assert exp_prev.status_code == 410
            assert not any(exp_sess["staging_id"] in k for k in objects.keys())

            # 8. Abandoned staging cleanup endpoint is idempotent & preserves registered evidence
            abandoned = client.post(
                "/api/evidence/archive/upload-session",
                json={"investigation_id": inv_a, "filename": "abandoned.zip", "file_size": 100},
            ).json()
            ab_put = url_request.Request(
                abandoned["upload_url"],
                data=_make_zip_bytes([("ab.txt", b"abandoned payload\n")]),
                headers={"Content-Type": "application/zip"},
                method="PUT",
            )
            with storage_service.url_request.urlopen(ab_put, timeout=10):
                pass

            db_gen2 = app.dependency_overrides[real_get_db]()
            db_sess2 = next(db_gen2)
            try:
                row2 = db_sess2.query(ArchiveStagingSession).filter(ArchiveStagingSession.id == abandoned["staging_id"]).first()
                row2.expires_at = datetime.now(timezone.utc) - timedelta(minutes=5)
                cancelled = db_sess2.get(ArchiveStagingSession, cancel_sess["staging_id"])
                cancelled.expires_at = datetime.now(timezone.utc) - timedelta(minutes=5)
                db_sess2.commit()
            finally:
                db_sess2.close()

            c1 = client.post("/api/evidence/archive/cleanup").json()
            assert c1["cleaned"] == 2 and c1["errors"] == 0
            assert not any(cancel_sess["staging_id"] in k for k in objects.keys())
            c2 = client.post("/api/evidence/archive/cleanup").json()
            assert c2["cleaned"] == 0 and c2["errors"] == 0
            assert not any(abandoned["staging_id"] in k for k in objects.keys())

            # Registered container + children & cloud objects remain intact after cleanup!
            assert len(client.get("/api/evidence", params={"investigation_id": inv_a}).json()) == 3
            assert client.get(f"/api/evidence/{arch_id}/integrity").json()["integrity_verified"] is True
    finally:
        app.dependency_overrides.clear()
        eng.dispose()
