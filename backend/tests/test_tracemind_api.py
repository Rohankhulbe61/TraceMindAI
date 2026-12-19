"""End-to-end backend API, local workspace persistence, and AI engine tests for TraceMind AI."""

from io import BytesIO
from docx import Document


def _make_docx_bytes(lines):
    doc = Document()
    for ln in lines:
        doc.add_paragraph(ln)
    buf = BytesIO()
    doc.save(buf)
    return buf.getvalue()


from tests.conftest import TEST_INVESTIGATOR_UID


def test_health_public_and_dashboard_requires_auth(test_ctx):
    client = test_ctx["client"]
    unauth = test_ctx["make_client"](None)

    res = unauth.get("/api/health")
    assert res.status_code == 200
    data_h = res.json()
    assert data_h["status"] == "healthy"
    assert data_h["workspace_mode"] == "supabase-auth"

    # Protected routes must reject unauthenticated access
    assert unauth.get("/api/dashboard").status_code == 401

    # Authenticated investigator loads their isolated empty dashboard cleanly
    dash = client.get("/api/dashboard")
    assert dash.status_code == 200
    data = dash.json()
    assert data["total_investigations"] == 0
    assert data["uploaded_evidence_files"] == 0
    assert data["finding_distribution"]
    assert data["review_status_breakdown"]


def test_investigation_lifecycle_and_workspace_profile(client):
    prof = client.get("/api/profile")
    assert prof.status_code == 200
    assert prof.json()["uid"] == TEST_INVESTIGATOR_UID

    upd_prof = client.put(
        "/api/profile",
        json={
            "workspace_name": "Cyber Cell Unit",
            "role": "Lead Forensic Analyst",
            "storage_mode": "LOCAL",
            "theme_preference": "light",
        },
    )
    assert upd_prof.status_code == 200
    assert upd_prof.json()["workspace_name"] == "Cyber Cell Unit"
    assert upd_prof.json()["theme_preference"] == "light"

    res = client.post(
        "/api/investigations",
        json={"id": "CASE-101", "title": "Wire Inquiry", "description": "Local workspace case"},
    )
    assert res.status_code == 201
    assert res.json()["owner_uid"] == TEST_INVESTIGATOR_UID

    # Duplicate ID rejected
    dup = client.post("/api/investigations", json={"id": "CASE-101", "title": "Dup"})
    assert dup.status_code == 409

    upd = client.patch("/api/investigations/CASE-101", json={"status": "ARCHIVED", "notes": "Updated note"})
    assert upd.status_code == 200
    assert upd.json()["status"] == "ARCHIVED"

    dele = client.delete("/api/investigations/CASE-101")
    assert dele.status_code == 204
    assert client.get("/api/investigations/CASE-101").status_code == 404


def test_invalid_upload_rejection_and_docx_ingestion(client):
    client.post("/api/investigations", json={"id": "CASE-SEC", "title": "Security Checks"})

    bad_ext = client.post(
        "/api/evidence/upload",
        data={"investigation_id": "CASE-SEC"},
        files={"files": ("payload.exe", b"MZ1234", "application/octet-stream")},
    )
    assert bad_ext.status_code == 400

    bad_pdf = client.post(
        "/api/evidence/upload",
        data={"investigation_id": "CASE-SEC"},
        files={"files": ("fake.pdf", b"not really a pdf", "application/pdf")},
    )
    assert bad_pdf.status_code == 400

    empty_txt = client.post(
        "/api/evidence/upload",
        data={"investigation_id": "CASE-SEC"},
        files={"files": ("empty.txt", b"", "text/plain")},
    )
    assert empty_txt.status_code == 400

    docx_bytes = _make_docx_bytes(
        [
            "2026-03-14 10:30:00 IST A payment was initiated under TXN-9001 from ACC-1111 for ₹12,500.",
            "Contact: investigator@agency.example",
        ]
    )
    ok = client.post(
        "/api/evidence/upload",
        data={"investigation_id": "CASE-SEC", "storage_mode": "LOCAL"},
        files={
            "files": (
                "../../etc/statement.docx",
                docx_bytes,
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            )
        },
    )
    assert ok.status_code == 201
    ev = ok.json()[0]
    assert ".." not in ev["original_filename"]
    assert ev["file_format"] == "DOCX"
    assert ev["storage_mode"] == "LOCAL"
    assert len(ev["sha256_hash"]) == 64

    integ = client.get(f"/api/evidence/{ev['id']}/integrity")
    assert integ.status_code == 200
    assert integ.json()["integrity_verified"] is True


def test_full_demo_pipeline_global_search_activity_and_pdf_report(client):
    demo_res = client.post("/api/demo/load")
    assert demo_res.status_code == 200
    payload = demo_res.json()
    inv_id = payload["investigation_id"]
    assert len(payload["ingested_evidence_ids"]) == 8

    gs = client.get("/api/search", params={"q": "TXN-2048"})
    assert gs.status_code == 200
    assert len(gs.json()["hits"]) >= 2

    graph = client.get(f"/api/analysis/{inv_id}/graph")
    assert graph.status_code == 200
    assert len(graph.json()["nodes"]) >= 8

    tl = client.get(f"/api/timeline/{inv_id}").json()
    assert tl["missing_timestamp_count"] >= 1
    assert tl["discrepancy_count"] >= 1

    con = client.get(f"/api/consistency/{inv_id}").json()
    assert "TRANSACTION_MISMATCH" in con["by_type"]
    assert "TIMESTAMP_MISMATCH" in con["by_type"]

    ver = client.get(f"/api/verification/{inv_id}").json()
    target_finding_id = ver["correlated_findings"][0]["id"]
    rev = client.post(
        f"/api/verification/{target_finding_id}/review",
        json={
            "review_status": "ACCEPTED",
            "reviewer_notes": "Confirmed TXN-2048 link.",
            "reviewer": "Lead Investigator",
            "target_type": "ECVE_FINDING",
        },
    )
    assert rev.status_code == 200

    act = client.get("/api/activity").json()
    assert len(act) >= 2
    notifs = client.get("/api/notifications").json()
    assert len(notifs) >= 1
    assert client.post("/api/notifications/read").status_code == 200

    rep = client.post(f"/api/reports/{inv_id}/generate")
    assert rep.status_code == 200
    assert rep.headers["content-type"] == "application/pdf"
    assert rep.content.startswith(b"%PDF-")


def test_investigation_id_space_normalization_and_validation(client):
    created = client.post(
        "/api/investigations",
        json={"id": "INV 089", "title": "Phishing Investigation"},
    )
    assert created.status_code == 201
    assert created.json()["id"] == "INV-089"

    invalid = client.post(
        "/api/investigations",
        json={"id": "INV@089", "title": "Invalid ID"},
    )
    assert invalid.status_code == 422
    detail = invalid.json().get("detail")
    assert isinstance(detail, list)
    assert any("letters, digits" in str(item.get("msg", "")) for item in detail)
