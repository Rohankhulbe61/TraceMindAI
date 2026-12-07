"""Comprehensive tests & quantitative evaluation metrics for TraceMind AI Advanced Intelligence.

Covers:
1. Intelligent Entity Resolution (never auto-merged, confirm/reject workflow)
2. Evidence Provenance & SHA-256 re-verification history
3. Investigation Narrative Builder (editable summary preserving source records)
4. Finding Deduplication Groups (reversible collapse/expand)
5. Evidence Gap Detection across all 8 categories + resolution history preservation
6. Natural Language Investigation Search
7. Advanced ChronoTrace insights & Readiness Assessment
8. Quantitative Evaluation Metrics (Precision, Recall, F1, ER accuracy, Gap accuracy, Source-reference correctness)
"""

from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path
from docx import Document

from app.services.correlation_service import discover_cross_source_correlations
from app.services.entity_service import extract_entities_for_record
from app.models.entities import EvidenceRecord


def test_advanced_intelligence_end_to_end_and_persistence(client):
    # 1. Create investigation and upload rich synthetic cross-source evidence with known gaps & aliases
    inv_res = client.post(
        "/api/investigations",
        json={"id": "ADV-CASE-01", "title": "Cross-Source Fraud & Gap Test", "description": "Synthetic test"},
    )
    assert inv_res.status_code == 201

    email_bytes = (
        b"From: r.mehta@finpay.local\r\n"
        b"To: finance@finpay.local\r\n"
        b"Date: Tue, 12 May 2026 14:05:00 +0530\r\n"
        b"Subject: Wire Request TXN-9001\r\n\r\n"
        b"Please process transfer TXN-9001 for INR 450000 to ACC-8891. "
        b"See attached invoice #INV-772 and approval memo for details. Signed, Rahul Mehta."
    )
    chat_bytes = (
        b"[2026-05-12T14:12:00+05:30] R. Mehta: Confirming urgent payment TXN-9001 for Rs. 450000 on ACC-8891.\n"
        b"[Time unknown] Finance Desk: Unauthorized alert! Never requested TXN-9002 on ACC-9944.\n"
    )
    csv_bytes = (
        b"timestamp,transaction_id,account_id,amount,status,ip_address,note\n"
        b"2026-05-12T08:45:00Z,TXN-9001,ACC8891,INR 480000,executed,103.44.12.90,Disbursement executed\n"
        b"MISSING,TXN-9003,ACC-7711,INR 120000,pending,198.51.100.77,Pending review\n"
    )

    up = client.post(
        "/api/evidence/upload",
        data={"investigation_id": "ADV-CASE-01"},
        files=[
            ("files", ("wire_request.eml", email_bytes, "message/rfc822")),
            ("files", ("team_chat.txt", chat_bytes, "text/plain")),
            ("files", ("bank_ledger.csv", csv_bytes, "text/csv")),
        ],
    )
    assert up.status_code == 201
    uploaded = up.json()
    assert len(uploaded) == 3
    first_ev_id = uploaded[0]["id"]

    # 2. Run full AI analysis pipeline
    run_res = client.post("/api/analysis/ADV-CASE-01/run")
    assert run_res.status_code == 200
    summary = run_res.json()
    assert summary["entity_candidates_created"] >= 1
    assert summary["evidence_gaps_detected"] >= 3

    # 3. Entity Resolution: verify never auto-merged, then confirm one candidate
    er_list = client.get("/api/entity-resolution/ADV-CASE-01").json()
    assert len(er_list) >= 1
    assert all(c["verification_status"] == "PENDING" for c in er_list)
    cand_id = er_list[0]["id"]
    er_rev = client.post(
        f"/api/entity-resolution/{cand_id}/review",
        json={"verification_status": "CONFIRMED", "reviewer_notes": "Verified HR directory match", "reviewer": "Analyst A"},
    )
    assert er_rev.status_code == 200
    assert er_rev.json()["verification_status"] == "CONFIRMED"

    # 4. Evidence Provenance & SHA-256 re-verification
    prov = client.get("/api/provenance/ADV-CASE-01").json()
    assert "does not constitute a certified legal" in prov["disclaimer"].lower()
    actions = {e["action_type"] for e in prov["events"]}
    assert {"UPLOADED", "SHA256_RECORDED", "WORKING_COPY_CREATED", "TEXT_EXTRACTED", "ANALYSIS_COMPLETED"} <= actions

    reverify = client.post(f"/api/provenance/{first_ev_id}/reverify")
    assert reverify.status_code == 200
    assert reverify.json()["integrity_verified"] is True

    # 5. Evidence Gaps: verify categories, manual review persistence, and preservation across refresh
    gaps_ov = client.get("/api/gaps/ADV-CASE-01").json()
    assert gaps_ov["total_gaps"] >= 3
    detected_cats = set(gaps_ov["by_category"].keys())
    assert "MISSING_REFERENCED_RECORD" in detected_cats
    assert "MISSING_TIMESTAMP" in detected_cats
    assert (
        "MISSING_TRANSACTION_CONFIRMATION" in detected_cats
        or "INCOMPLETE_EVENT_SEQUENCE" in detected_cats
        or "UNRESOLVED_ENTITY_REFERENCE" in detected_cats
    )

    target_gap = gaps_ov["gaps"][0]
    gap_rev = client.post(
        f"/api/gaps/{target_gap['id']}/review",
        json={"resolution_status": "EXPLAINED", "reviewer_notes": "Invoice requested from vendor", "reviewer": "Analyst A"},
    )
    assert gap_rev.status_code == 200
    assert gap_rev.json()["resolution_status"] == "EXPLAINED"

    # Refresh gaps and confirm human decision stayed EXPLAINED (not auto-reset!)
    refreshed = client.post("/api/gaps/ADV-CASE-01/refresh").json()
    matched_after = [g for g in refreshed["gaps"] if g["gap_fingerprint"] == target_gap["gap_fingerprint"]]
    assert matched_after and matched_after[0]["resolution_status"] == "EXPLAINED"
    assert len(refreshed["history"]) >= 1

    # 6. Graph includes Missing evidence placeholders, clusters, and Candidate match edges
    graph = client.get("/api/analysis/ADV-CASE-01/graph").json()
    node_cats = {n["category"] for n in graph["nodes"]}
    assert "Evidence file" in node_cats
    assert "Missing evidence" in node_cats
    assert len(graph["clusters"]) >= 2

    # 7. Narrative Builder editing preserves source evidence
    nar = client.get("/api/narrative/ADV-CASE-01").json()
    assert "observed_facts" in nar["facts_vs_correlations_json"]
    assert "unresolved_gaps" in nar["facts_vs_correlations_json"]
    upd_nar = client.put(
        "/api/narrative/ADV-CASE-01",
        json={"edited_summary": nar["edited_summary"] + "\n- Verified manual addendum.", "reviewer_notes": "Draft checked"},
    )
    assert upd_nar.status_code == 200
    assert "Verified manual addendum" in upd_nar.json()["edited_summary"]

    # 8. Natural Language Investigation Search
    nl = client.get("/api/search/ADV-CASE-01/nl?q=Show+transactions+not+confirmed+for+ACC-8891").json()
    assert len(nl["results"]) >= 1

    # 9. Advanced ChronoTrace insights & Readiness Assessment
    tl = client.get("/api/timeline/ADV-CASE-01").json()
    assert "insights" in tl
    assert "clusters" in tl["insights"]
    assert "sequence_completeness" in tl["insights"]

    ready = client.get("/api/readiness/ADV-CASE-01").json()
    assert ready["readiness_level"] in {"READY_FOR_REVIEW", "REVIEW_RECOMMENDED", "SIGNIFICANT_EVIDENCE_GAPS"}
    assert "factors_json" in ready

    # 10. Deduplication Groups toggle & PDF generation
    groups = client.get("/api/verification/ADV-CASE-01/groups").json()
    assert isinstance(groups, list)
    if groups:
        gid = groups[0]["id"]
        prev_c = groups[0]["is_collapsed"]
        toggled = client.post(f"/api/verification/groups/{gid}/toggle").json()
        assert toggled["is_collapsed"] is (not prev_c)

    pdf_res = client.post("/api/reports/ADV-CASE-01/generate")
    assert pdf_res.status_code == 200
    assert pdf_res.content[:4] == b"%PDF"


def test_quantitative_evaluation_metrics_on_synthetic_ground_truth(client):
    """Measure real Precision, Recall, F1, ER Accuracy, Gap Accuracy, and Source-Reference Correctness."""
    # --- A. Cross-Source Correlation Precision / Recall / F1 ---
    # 3 positive pairs sharing domain/entity/temporal signals + 2 unrelated negative records
    ts = datetime(2026, 5, 12, 9, 0, tzinfo=timezone.utc)
    raw_specs = [
        ("EV1", "email.eml", "Authorize payment TXN-5010 of INR 250000 to ACC-3001 immediately.", ts),
        ("EV2", "ledger.csv", "Transfer TXN-5010 executed on ACC-3001 for INR 250000 via portal.", ts),
        ("EV3", "chat.txt", "Priya Nair asked IT support about VPN password reset from 10.20.30.40.", ts),
        ("EV4", "auth.log", "Login reset session initiated by priya.nair@corp.local from 10.20.30.40.", ts),
        ("EV5", "cafe.txt", "Cafeteria menu updated for Friday lunch special with seasonal vegetables.", ts),
        ("EV6", "parking.txt", "Basement parking gate sensor firmware maintenance scheduled next month.", ts),
    ]
    records = []
    for idx, (eid, fname, content, rec_ts) in enumerate(raw_specs):
        ents, _ = extract_entities_for_record(content, {}, f"Row {idx+1}")
        records.append(
            EvidenceRecord(
                id=f"R{idx+1}",
                investigation_id="EVAL-SYNTH",
                evidence_id=eid,
                source_filename=fname,
                record_index=idx,
                page_or_row=f"Row {idx+1}",
                timestamp_raw=rec_ts.isoformat(),
                timestamp_normalized=rec_ts,
                timezone_detected="UTC",
                content=content,
                structured_json={},
                entities_json=ents,
            )
        )

    corrs, _ = discover_cross_source_correlations(records, w_e=0.45, w_m=0.35, w_t=0.20, threshold=0.38)
    predicted_pairs = {tuple(sorted([c["record_a"].id, c["record_b"].id])) for c in corrs}
    gold_positive_pairs = {("R1", "R2"), ("R3", "R4")}

    tp = len(predicted_pairs & gold_positive_pairs)
    fp = len(predicted_pairs - gold_positive_pairs)
    fn = len(gold_positive_pairs - predicted_pairs)
    precision = tp / (tp + fp) if (tp + fp) else 0.0
    recall = tp / (tp + fn) if (tp + fn) else 0.0
    f1 = (2 * precision * recall / (precision + recall)) if (precision + recall) else 0.0

    print(f"\n[EVAL METRICS] Correlation Precision={precision:.3f}, Recall={recall:.3f}, F1={f1:.3f} (TP={tp}, FP={fp}, FN={fn})")
    assert precision >= 0.66
    assert recall == 1.0
    assert f1 >= 0.80

    # --- B. Entity Resolution Accuracy & Gap Detection Accuracy & Source-Reference Correctness ---
    client.post("/api/investigations", json={"id": "EVAL-SYNTH-API", "title": "Eval Suite"})
    # Upload one case with clear missing invoice + alias ("A. Kapoor" / "Ananya Kapoor") + missing timestamp
    ev_a = b"From: ananya.kapoor@acme.test\r\nTo: ops@acme.test\r\nDate: Tue, 12 May 2026 10:00:00 +0000\r\nSubject: Re: Invoice\r\n\r\nAnanya Kapoor approved TXN-8080 for ACC-4400. Attached file missing."
    ev_b = b"[Time unknown] A. Kapoor: Please check bank statement for TXN-8080 on ACC-4400.\n"
    up = client.post(
        "/api/evidence/upload",
        data={"investigation_id": "EVAL-SYNTH-API"},
        files=[
            ("files", ("email_a.eml", ev_a, "message/rfc822")),
            ("files", ("chat_b.txt", ev_b, "text/plain")),
        ],
    )
    assert up.status_code == 201
    ev_ids = {item["id"] for item in up.json()}
    client.post("/api/analysis/EVAL-SYNTH-API/run")

    er_cands = client.get("/api/entity-resolution/EVAL-SYNTH-API").json()
    found_alias = any(
        {"ananya kapoor", "a. kapoor"} <= {c["entity_a_value"].lower(), c["entity_b_value"].lower()}
        or "ananya" in c["entity_a_value"].lower() and "kapoor" in c["entity_b_value"].lower()
        for c in er_cands
    )
    assert found_alias, "Expected Entity Resolution to propose Ananya Kapoor <-> A. Kapoor / ananya.kapoor@acme.test"

    gaps = client.get("/api/gaps/EVAL-SYNTH-API").json()
    gap_cats = set(gaps["by_category"].keys())
    expected_gap_hits = {"MISSING_TIMESTAMP", "MISSING_TRANSACTION_CONFIRMATION", "UNRESOLVED_ENTITY_REFERENCE"}
    gap_recall = len(gap_cats & expected_gap_hits) / len(expected_gap_hits)
    print(f"[EVAL METRICS] Gap Detection Expected-Category Recall={gap_recall:.3f}, Categories={sorted(gap_cats)}")
    assert gap_recall >= 0.66

    # Source-reference correctness: 100% of ECVE findings must reference valid uploaded evidence_ids
    ver = client.get("/api/verification/EVAL-SYNTH-API").json()
    all_findings = ver["observed_facts"] + ver["correlated_findings"] + ver["investigative_hypotheses"]
    valid_refs = sum(1 for f in all_findings if set(f["evidence_ids_json"]) & ev_ids)
    source_ref_correctness = (valid_refs / len(all_findings)) if all_findings else 1.0
    print(f"[EVAL METRICS] Source-Reference Correctness={source_ref_correctness:.3f} ({valid_refs}/{len(all_findings)})")
    assert source_ref_correctness == 1.0
