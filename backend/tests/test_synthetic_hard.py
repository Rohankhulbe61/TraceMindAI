"""Comprehensive regression & acceptance suite for TM-SYNTH-2026-027 (AT-01..AT-15)."""

import csv
from datetime import datetime, timezone
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys

import pymupdf as fitz
import pytest

from app.services.session_context_service import resolve_ip_at_time
from app.services.structured_log_config import load_structured_log_config
from app.services.structured_log_parser import parse_structured_log_text
from app.services.structured_intel_service import run_structured_log_pipeline
from tools.evaluate_synthetic import evaluate_results

FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures"
DATASET_PATH = FIXTURES_DIR / "TraceMind_Synthetic_Forensic_Dataset_HARD_TM-SYNTH-2026-027.txt"
GT_PATH = FIXTURES_DIR / "TraceMind_HARD_TM-SYNTH-2026-027_ground_truth.json"
GEN_PATH = FIXTURES_DIR / "gen.py"


def _load_fixture():
    raw_bytes = DATASET_PATH.read_bytes()
    assert hashlib.sha256(raw_bytes).hexdigest().startswith("f559365399ac1f7b0df29b79b43dee89")
    gt = json.loads(GT_PATH.read_text(encoding="utf-8"))
    return raw_bytes, gt


def test_tm_synth_027_end_to_end_acceptance(client):
    raw_bytes, gt = _load_fixture()

    # Upload dataset to a fresh investigation (NEVER feeding ground_truth.json or ANSWER_KEY.md)
    inv_res = client.post(
        "/api/investigations",
        json={"id": "TM-027", "title": "Northstar Multi-Day Intrusion Stress Test"},
    )
    assert inv_res.status_code == 201

    up = client.post(
        "/api/evidence/upload",
        data={"investigation_id": "TM-027"},
        files=[("files", (DATASET_PATH.name, raw_bytes, "text/plain"))],
    )
    assert up.status_code == 201

    # Run analysis pipeline twice to verify determinism & review persistence
    run1 = client.post("/api/analysis/TM-027/run")
    assert run1.status_code == 200
    s1 = run1.json()

    # Export machine-readable results.json
    res_resp = client.get("/api/reports/TM-027/results.json")
    assert res_resp.status_code == 200
    sa = res_resp.json()

    # AT-01: Structured key=value parsing
    assert sa["total_event_lines"] == 2187
    assert sa["distinct_event_count"] == 2183
    assert sa["distinct_event_id_count"] == 2182
    assert sa["duplicate_count"] == 4

    # AT-02: Data-quality defects — exact 13/13, zero false positives
    ok, eval_report = evaluate_results(gt, sa)
    assert eval_report["quality_missing"] == []
    assert eval_report["quality_extra"] == []
    q_kinds = [q["kind"] for q in sa["quality_findings"]]
    assert q_kinds.count("DUPLICATE") == 4
    assert q_kinds.count("ID_COLLISION") == 1
    assert q_kinds.count("TRUNCATED_RECORD") == 3
    assert q_kinds.count("MISSING_FIELD") == 3
    assert q_kinds.count("UNQUOTED_VALUE") == 1
    assert q_kinds.count("OFFSET_MISSING") == 1

    # AT-03: Timestamp & timezone handling (EVT-01675 must NOT be shifted to 05:44 IST!)
    tl = client.get("/api/timeline/TM-027").json()
    assert tl["total_events"] == 2183  # Exact dedupe, zero header/footer undated claims
    assert tl["missing_timestamp_count"] == 0  # AT-05: 0 undated claims!
    ev_1675 = [e for e in tl["events"] if "event_id=EVT-01675" in e["description"]][0]
    assert ev_1675["normalized_timestamp"].startswith("2026-12-03T10:59:18")
    assert "ASSUMED_TZ" in ev_1675["timezone_info"]
    assert "EDR" in ev_1675["timezone_info"]

    ev_0390 = [e for e in tl["events"] if "event_id=EVT-00390" in e["description"]][0]
    assert ev_0390["normalized_timestamp"].startswith("2026-12-01T00:18:12")
    ev_0512 = [e for e in tl["events"] if "event_id=EVT-00512" in e["description"]][0]
    assert ev_0512["normalized_timestamp"].startswith("2026-12-01T03:33:10")

    # AT-04: Clock skew correction (Proxy <= 15s error on ALL malicious Proxy rows) + LATE_INGEST
    clk = sa["clock_analysis"]
    assert any(sf["source"] == "Proxy" and sf["confidence"] == "HIGH" for sf in clk["skew_findings"])
    assert any(sf["source"] == "EDR" and sf["host"] == "SRV-APP-02" and sf["status"] == "VERIFIED_CORRECTED" for sf in clk["skew_findings"])
    assert any(li["source"] == "EDR" and li["host"] == "SRV-SQL-01" and li["count"] == 6 for li in clk["late_ingest_findings"])

    gt_map = {(e["event_id"], e["source"], e["type"]): e for e in gt["labeled_events"]}
    for ev in tl["events"]:
        if "source=Proxy" in ev["description"] or ("source=EDR" in ev["description"] and "host=SRV-APP-02" in ev["description"]):
            # Extract event_id/type cleanly
            toks = dict(t.split("=", 1) for t in ev["description"].split() if "=" in t)
            g = gt_map.get((toks.get("event_id"), toks.get("source"), toks.get("type")))
            if g and g["label"] == "MAL":
                norm_dt = datetime.fromisoformat(ev["normalized_timestamp"].replace("Z", "+00:00"))
                if norm_dt.tzinfo is None:
                    norm_dt = norm_dt.replace(tzinfo=timezone.utc)
                true_dt = datetime.fromisoformat(g["true_utc"])
                assert abs((norm_dt - true_dt).total_seconds()) <= 15.0

    # AT-05: Zero EvidenceX alerts and zero hypotheses reference lines 1-25 header
    con = client.get("/api/consistency/TM-027").json()
    assert con["total_findings"] >= 15
    resolved = [f for f in con["findings"] if f["resolution_status"] == "RESOLVED_BY_CORRECTION"]
    assert len(resolved) == 2 and all(f["skew_finding_id"] for f in resolved)
    for cf in con["findings"]:
        assert "TRACEMIND AI — SYNTHETIC" not in cf["record_a_summary"]
        assert "RFC 5737" not in cf["explanation"]

    # AT-06: VPN lease table pool-reuse resolution
    leases = []
    for l in sa["leases"]:
        leases.append({
            **l,
            "start": datetime.fromisoformat(l["start"]),
            "end": datetime.fromisoformat(l["end"]) if l["end"] else None,
        })
    l_att = resolve_ip_at_time("10.20.9.77", datetime(2026, 12, 1, 3, 31, 5, tzinfo=timezone.utc), leases, ["10.20.9.0/24"])
    l_leg = resolve_ip_at_time("10.20.9.77", datetime(2026, 12, 2, 19, 30, 0, tzinfo=timezone.utc), leases, ["10.20.9.0/24"])
    assert l_att["user"] == "finance.user" and l_att["external_ip"] == "198.51.100.23"
    assert l_leg["user"] == "m.chen" and l_leg["external_ip"] == "203.0.113.55"

    # AT-07 & AT-08: Stage recall >= 90%, zero decoy false positives, all decoys explained
    assert eval_report["precision"] == eval_report["event_recall"] == 1
    assert tl["discrepancy_count"] <= 10
    assert tl["corrected_count"] == 503
    assert sum(e["timestamp_status"] == "CORRECTED" and "source=Proxy" in e["description"]
               for e in tl["events"]) == 476
    assert ok, f"Evaluation failed: {eval_report}"
    assert eval_report["stage_recall"] >= 0.90
    assert eval_report["stages_found"] >= 20
    assert eval_report["decoys_wrongly_malicious"] == []
    assert eval_report["decoys_explained"] == 121
    assert eval_report["explainability_coverage"] == 1.0

    # AT-09: Structured Level 2 cross-source correlations
    ver = client.get("/api/verification/TM-027").json()
    assert len(ver["correlated_findings"]) >= 8
    corr_titles = " ".join(c["title"].lower() for c in ver["correlated_findings"])
    assert "vpn" in corr_titles and "idp" in corr_titles
    assert "dns" in corr_titles and "http post" in corr_titles
    assert "551,469,991" in corr_titles
    assert "bec" in corr_titles or "bank change" in corr_titles

    # AT-10: Top-ranked Level 3 hypothesis covers >= 18/22 stages and names core entities/IOCs
    top_hyp = sa["hypotheses"][0]
    assert top_hyp["stage_count"] >= 18
    assert top_hyp["guilt_probability_assigned"] is False
    hyp_blob = top_hyp["explanation"]
    for tok in (
        "finance.user", "svc-sql", "admin.ops", "r.patel",
        "SRV-SQL-01", "SRV-DC-01", "SRV-FILE-01", "SRV-APP-02",
        "198.51.100.23", "198.51.100.88", "192.0.2.55", "203.0.113.140", "t7.upd-sync-example.test",
    ):
        assert tok in hyp_blob, f"Missing '{tok}' in top hypothesis"

    # AT-11: Actionable gaps <= 15, no message-text noise, includes SRV-FILE-01 silence gap
    gaps_resp = client.get("/api/gaps/TM-027").json()
    assert 1 <= gaps_resp["total_gaps"] <= 15
    gap_titles = " ".join(g["title"].lower() for g in gaps_resp["gaps"])
    assert "ticket updated" not in gap_titles
    assert "ticket opened" not in gap_titles
    assert "srv-file-01" in gap_titles and "silence" in gap_titles

    before = client.get("/api/readiness/TM-027").json()
    print("Readiness", before["readiness_score"], before["uncapped_level"], before["capped_by"],
          "corrected", tl["corrected_count"], "flagged", tl["discrepancy_count"])
    refreshed = client.post("/api/gaps/TM-027/refresh").json()
    assert before["capped_by"] == "4 HIGH gaps" and before["uncapped_level"] == "REVIEW_RECOMMENDED"
    assert refreshed["total_gaps"] == before["factors_json"]["open_gaps_count"] == 7
    assert refreshed["gaps"] == gaps_resp["gaps"]
    assert client.get("/api/readiness/TM-027").json()["readiness_score"] == before["readiness_score"]
    assert top_hyp["confidence"] == "HIGH" and top_hyp["stage_count"] == 22
    assert len(set(top_hyp["recommended_actions"])) == 5
    assert "a.kowalski" in top_hyp["entities"]["targeted_accounts"]
    assert {"finance.user","svc-sql","admin.ops","r.patel"} <= set(top_hyp["entities"]["compromised_accounts"])
    explained = [f for f in sa["findings"] if f["label"] == "explained"]
    assert sum(f["event_count"] for f in explained) == len({i for f in explained for i in f["event_ids"]})
    assert {"S6-Kerberoast","S10-PassTheHash"} <= {f["stage_hint"] for f in sa["findings"] if f["rule"] == "R27"}
    # AT-12: Entity resolution classifies examp1e as TYPOSQUAT/HOMOGLYPH and binds VPN lease
    er_resp = client.get("/api/entity-resolution/TM-027").json()
    assert any("TYPOSQUAT/HOMOGLYPH" in c["candidate_key"] and "examp1e" in c["entity_a_value"] + c["entity_b_value"] for c in er_resp)
    assert any("198.51.100.23" in c["entity_a_value"] and "10.20.9.77" in c["entity_b_value"] and "finance.user" in c["entity_b_value"] for c in er_resp)

    graph = client.get("/api/analysis/TM-027/graph").json()
    counts = client.get("/api/analysis/TM-027/results").json()
    assert graph["stats"]["entity_counts_distinct"] == counts["entity_counts_distinct"]
    assert sum(counts["entity_counts_distinct"].values()) == len(counts["unique_entities"])
    labels = {n["label"] for n in graph["nodes"]}
    assert {"finance.user", "svc-sql", "r.patel", "admin.ops", "10.20.9.77", "SRV-SQL-01",
            "192.0.2.55", "203.0.113.140"} <= labels and "192.0.2.10" not in labels
    assert len(graph["edges"]) >= 10 and all(e["data"]["event_ids"] for e in graph["edges"])
    narrative = client.post("/api/narrative/TM-027/regenerate").json()
    sections = narrative["sections_json"]
    assert len(set(sections["chronological_relationships"])) == 22
    assert {c["event_id"] for c in sections["key_cited_records"]} <= {
        e["event_id"] for e in gt["labeled_events"] if e["label"] == "MAL"}
    # AT-13: Findings-first PDF report <= 80 pages + companion CSV of collapsed series members
    rep = client.post("/api/reports/TM-027/generate")
    assert rep.status_code == 200
    assert rep.headers["content-type"] == "application/pdf"
    doc = fitz.open(stream=rep.content, filetype="pdf")
    page_count = len(doc)
    full_pdf = "\n".join(p.get_text("text") for p in doc)
    for page in doc:
        words = sorted(page.get_text("words"), key=lambda w: w[1])
        for i, a in enumerate(words):
            for b in words[i+1:]:
                if b[1] >= a[3]-1:
                    break
                assert min(a[2], b[2])-max(a[0], b[0]) <= 1, (page.number, a, b)
    doc.close()
    outline = client.get("/api/reports/TM-027/outline").json()["sections"]
    assert all(title in " ".join(full_pdf.split()) for title in outline)
    assert "4 HIGH gaps" in " ".join(full_pdf.split())
    assert page_count <= 80, f"PDF report too long: {page_count} pages"
    assert full_pdf.index("Key Findings") < full_pdf.index("Appendix")
    assert "551,469,991" in full_pdf
    assert "284,910.00" in full_pdf

    csv_resp = client.get("/api/reports/TM-027/series.csv")
    assert csv_resp.status_code == 200
    csv_rows = list(csv.DictReader(io.StringIO(csv_resp.text)))
    assert len(csv_rows) >= 300  # C2 (147) + Exfil (57) + DNS tunnel (138) + background

    # AT-14: Readiness score improved well above 39.2 baseline with explicit factor breakdown
    rdy = client.get("/api/readiness/TM-027").json()
    assert rdy["readiness_score"] > 60.0
    for k in ("parse_success_rate", "entity_resolution_coverage", "clock_sync_confidence", "independent_sources_count"):
        assert k in rdy["factors_json"]

    print(
        f"\n[TM-027 SUMMARY] recall={eval_report['stage_recall']:.2f} "
        f"({eval_report['stages_found']}/{eval_report['stages_total']}), "
        f"decoys_bad={len(eval_report['decoys_wrongly_malicious'])}, "
        f"decoys_explained={eval_report['decoys_explained']}/{eval_report['decoys_total']}, "
        f"evidencex_alerts={con['total_findings']}, "
        f"l2_corr={len(ver['correlated_findings'])}, "
        f"l3_hyp={len(ver['investigative_hypotheses'])}, "
        f"gaps={gaps_resp['total_gaps']}, "
        f"er={len(er_resp)}, "
        f"readiness={rdy['readiness_score']:.1f}/100, "
        f"pdf_pages={page_count}, "
        f"csv_series_rows={len(csv_rows)}"
    )

    # Determinism & human review workflow preservation across re-analysis
    target_id = ver["observed_facts"][0]["id"]
    rev_res = client.post(
        f"/api/verification/{target_id}/review",
        json={"review_status": "ACCEPTED", "reviewer_notes": "Confirmed via IdP", "target_type": "ECVE_FINDING"},
    )
    assert rev_res.status_code == 200

    other = ver["observed_facts"][1]["id"]
    assert client.post(f"/api/verification/{other}/review", json={
        "review_status": "REJECTED", "reviewer_notes": "Rejected after lookup", "target_type": "ECVE_FINDING"
    }).status_code == 200
    with fitz.open(stream=client.post("/api/reports/TM-027/generate").content, filetype="pdf") as reviewed:
        text = " ".join(" ".join(page.get_text() for page in reviewed).split())
        assert "All findings remain PENDING" not in text
        for phrase in ("ACCEPTED 1", "REJECTED 1", "Confirmed via IdP", "Rejected after lookup", "DRAFT"):
            assert phrase in text
    run2 = client.post("/api/analysis/TM-027/run")
    assert run2.status_code == 200
    assert run2.json()["ecve_findings_created"] == s1["ecve_findings_created"]
    ver2 = client.get("/api/verification/TM-027").json()
    accepted = [f for f in ver2["observed_facts"] if f["review_status"] == "ACCEPTED"]
    assert len(accepted) == 1 and accepted[0]["id"] == target_id


@pytest.mark.parametrize("seed", [998877, 424242])
def test_generalization_on_fresh_seeds(tmp_path, seed):
    """Verify recall >= 0.85 and zero decoy false positives on fresh random seeds."""
    proc = subprocess.run([sys.executable, str(GEN_PATH), "--seed", str(seed), "--out-dir", str(tmp_path)], check=True)
    assert proc.returncode == 0

    ds_txt = (tmp_path / "TraceMind_Synthetic_Forensic_Dataset_HARD_TM-SYNTH-2026-027.txt").read_text(encoding="utf-8")
    gt = json.loads((tmp_path / "TraceMind_HARD_TM-SYNTH-2026-027_ground_truth.json").read_text(encoding="utf-8"))

    cfg = load_structured_log_config()
    parsed = parse_structured_log_text(ds_txt)
    sa = run_structured_log_pipeline(parsed, cfg)
    ok, report = evaluate_results(gt, sa)
    assert report["stage_recall"] >= 0.85, f"Seed {seed} low recall: {report}"
    assert report["decoys_wrongly_malicious"] == [], f"Seed {seed} decoy FP: {report}"
    assert report["quality_missing"] == [] and report["quality_extra"] == [], f"Seed {seed} quality mismatch: {report}"
