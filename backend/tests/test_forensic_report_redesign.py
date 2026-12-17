"""Regression tests for forensic report redesign, archive/README classification, entities, grouping, timeline & readiness."""

import io
import zipfile

import pymupdf as fitz

from app.services.evidence_classification import classify_evidence_role
from tests.test_tm_2026_014_audit import (
    TM_014_CHAT,
    TM_014_EMAIL,
    TM_014_INCIDENT_REPORT,
    TM_014_LOGIN_LOGS,
    TM_014_NETWORK,
    TM_014_STATEMENT,
)

CID01_README = (
    b"TraceMind AI \xe2\x80\x94 TM-2026-014 Synthetic Evidence Dataset\n\n"
    b"Scenario:\n"
    b"Suspected phishing followed by possible unauthorised access to a corporate email account.\n\n"
    b"Evidence files:\n"
    b"1. email_01.eml\n"
    b"2. login_logs.csv\n"
    b"3. employee_statement.txt\n"
    b"4. internal_chat.txt\n"
    b"5. incident_report.txt\n"
    b"6. network_events.csv\n\n"
    b"Suggested workflow:\n"
    b"1. Create a separate synthetic investigation in TraceMind AI.\n"
    b"2. Upload all six evidence files.\n"
    b"3. Run analysis.\n"
    b"4. Review ChronoTrace, EvidenceX and ECVE.\n"
    b"5. Refresh and verify persistence.\n"
    b"6. Generate a PDF report.\n\n"
    b"Important:\n"
    b"All people, domains, IP addresses, events and records in this dataset are fictional.\n"
    b"This dataset is for software testing only. Findings are investigative indicators,\n"
    b"not proof of a real incident or individual wrongdoing.\n"
)


def _build_cid01_zip() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("README.txt", CID01_README)
        zf.writestr("email_01.eml", TM_014_EMAIL)
        zf.writestr("login_logs.csv", TM_014_LOGIN_LOGS)
        zf.writestr("employee_statement.txt", TM_014_STATEMENT)
        zf.writestr("internal_chat.txt", TM_014_CHAT)
        zf.writestr("incident_report.txt", TM_014_INCIDENT_REPORT)
        zf.writestr("network_events.csv", TM_014_NETWORK)
    return buf.getvalue()


def test_cid01_archive_classification_clean_extraction_and_pdf_redesign(client):
    """Verify full CID-01 ZIP pipeline: 1 container, 1 doc README, 6 incident files, zero HTML leakage, 12 sections."""
    inv_res = client.post(
        "/api/investigations",
        json={
            "id": "CID-01",
            "title": "TM-2026-014 | Suspected Phishing and Unauthorised Account Access Investigation",
            "description": "Synthetic cybersecurity scenario examining six digital evidence files.",
            "notes": (
                "**Initial Investigation Note — TM-2026-014**\n\n"
                "**Key entities and indicators:**\n"
                "- Affected employee: Arjun Mehta\n"
                "- Other referenced individual: Neha Sharma\n"
            ),
        },
    )
    assert inv_res.status_code == 201

    zip_bytes = _build_cid01_zip()
    prev_res = client.post(
        "/api/evidence/archive/preview",
        data={"investigation_id": "CID-01"},
        files={"file": ("TM-2026-014_Synthetic_Evidence.zip", zip_bytes, "application/zip")},
    )
    assert prev_res.status_code == 200
    preview = prev_res.json()
    assert preview["supported_files"] == 7

    selected_paths = [e["archive_path"] for e in preview["entries"] if e["validation_status"] == "VALID"]
    imp_res = client.post(
        "/api/evidence/archive/import",
        json={
            "investigation_id": "CID-01",
            "preview_token": preview["preview_token"],
            "selected_paths": selected_paths,
        },
    )
    assert imp_res.status_code == 201
    imp = imp_res.json()
    assert imp["imported_count"] == 7
    assert imp["archive_evidence"]["is_archive_container"] is True

    # Run full analysis pipeline
    run_res = client.post("/api/analysis/CID-01/run")
    assert run_res.status_code == 200
    summary = run_res.json()
    # README.txt must be excluded from analytical incident artifact count (6, not 7 or 8)
    assert summary["evidence_files_processed"] == 6

    # 1. Inspect README preview & entity cleanliness
    ev_list = client.get("/api/evidence?investigation_id=CID-01").json()
    assert len(ev_list) == 8  # 1 container + 7 extracted files in Vault
    by_name = {e["original_filename"]: e for e in ev_list}
    readme_prev = client.get(f"/api/evidence/{by_name['README.txt']['id']}/preview").json()
    readme_ents = [e for r in readme_prev["records"] for e in r.get("entities_json", [])]
    assert readme_ents == []

    all_ent_values = set()
    for fname, ev in by_name.items():
        if ev["is_archive_container"]:
            continue
        ep = client.get(f"/api/evidence/{ev['id']}/preview").json()
        for r in ep["records"]:
            for e in r.get("entities_json", []):
                all_ent_values.add((e["entity_type"], e["value"]))

    assert ("PERSON", "Synthetic Evidence") not in all_ent_values
    assert ("PERSON", "Scenario") not in all_ent_values
    assert ("PERSON", "Important") not in all_ent_values
    assert ("AMOUNT", "rs") not in all_ent_values
    assert ("LOCATION", "AI") not in all_ent_values
    assert ("PERSON", "Arjun Mehta") in all_ent_values
    assert ("PERSON", "Neha Sharma") in all_ent_values

    # 2. ChronoTrace must exclude README.txt completely
    tl = client.get("/api/timeline/CID-01").json()
    tl_sources = {e["source_filename"] for e in tl["events"]}
    assert "README.txt" not in tl_sources
    assert tl["insights"]["sequence_completeness"]["total_events"] == len(tl["events"])

    # 3. EvidenceX must not emit findings on README.txt
    con = client.get("/api/consistency/CID-01").json()
    assert all(
        f["record_a_source"] != "README.txt" and f.get("record_b_source") != "README.txt"
        for f in con["findings"]
    )

    # 4. Readiness must count only 6 incident evidence files and use honest methodology label
    rdy = client.get("/api/readiness/CID-01").json()
    assert rdy["factors_json"]["evidence_files_count"] == 6
    assert "technical_completeness_ratio" in rdy["factors_json"]
    if "linear-scoring-fallback" in rdy["explanation"]:
        assert "deterministic" in rdy["explanation"].lower()
        assert "ml readiness score" not in rdy["explanation"].lower()

    # 5. Repetitive network_events <-> login_logs IP-matched pairs should be grouped cleanly
    groups = client.get("/api/verification/CID-01/groups").json()
    ecve_groups = [g for g in groups if g["group_type"] == "ECVE_FINDING"]
    assert len(ecve_groups) >= 1
    assert any("103.45.67.89" in g["dedup_reason"] or "shared ip" in g["summary"].lower() for g in ecve_groups)

    # 6. Generate redesigned PDF & validate visual structure + zero HTML leakage across all pages
    rep = client.post("/api/reports/CID-01/generate")
    assert rep.status_code == 200
    assert rep.headers["content-type"] == "application/pdf"
    assert rep.content.startswith(b"%PDF-")

    doc = fitz.open(stream=rep.content, filetype="pdf")
    assert len(doc) >= 5
    page_texts = [page.get_text("text") for page in doc]
    full_pdf_text = "\n".join(page_texts)
    doc.close()

    # Cover Page checks (Page 1)
    p1 = page_texts[0]
    assert "TraceMind" in p1
    assert "DIGITAL FORENSIC INTELLIGENCE REPORT" in p1
    assert "CID-01" in p1
    assert "TM-2026-014" in p1
    assert "Page 1 of" not in p1  # Cover page must not show interior page footer

    # Executive Summary & Interior page checks (Page 2+)
    assert "Executive Summary" in page_texts[1]
    assert "Page 2 of" in page_texts[1]

    # Zero HTML or Markdown leakage and zero mid-token PERSON=a truncation
    for forbidden in ("<b>", "</b>", "<br/>", "&lt;b&gt;", "**Initial", "**Key", "PERSON=a\n", "PERSON=arj"):
        assert forbidden not in full_pdf_text, f"Found unexpected markup/truncation artifact: {forbidden!r}"

    # All 12 reorganized sections present
    for sec in (
        "1. Investigation Overview",
        "2. Evidence Inventory and Integrity",
        "3. Extracted Observations",
        "4. AI-Assisted Correlations and Hypotheses",
        "5. ChronoTrace Incident Timeline",
        "6. EvidenceX Inconsistency Analysis",
        "7. Human Verification and Audit Trail",
        "8. Evidence Gap Analysis",
        "9. Entity Resolution",
        "10. Investigator Narrative Summary",
        "11. Methodology and Limitations",
        "12. Source References and Appendix",
    ):
        assert sec in full_pdf_text, f"Missing expected section heading: {sec}"

    # Archive container vs documentation vs incident artifacts clearly separated
    assert "Uploaded Archive Containers (.ZIP)" in full_pdf_text
    assert "Documentation / Reference Files" in full_pdf_text
    assert "Incident Evidence Artifacts (Analyzed)" in full_pdf_text
    assert "6 Incident File(s)" in full_pdf_text
    assert "NO HUMAN REVIEW DECISIONS RECORDED" in full_pdf_text
    assert classify_evidence_role(
        type("StubEv", (), {"is_archive_container": False, "file_format": "TXT", "original_filename": "README.txt", "archive_relative_path": "README.txt", "extracted_text": ""})()
    ) == "DOCUMENTATION"
