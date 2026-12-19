"""End-to-end validation suite for TraceMind AI using Case TM-2026-014."""

from datetime import datetime, timezone
from app.models.entities import EvidenceRecord
from app.services.verification_service import build_ecve_findings


TM_014_EMAIL = (
    b"\r\n"
    b"From: IT Support <support@corp-security.example>\r\n"
    b"To: arjun.mehta@example.com\r\n"
    b"Date: 2026-12-10 09:14:00\r\n"
    b"Subject: Urgent: Account Verification Required\r\n\r\n"
    b"Your corporate email account requires immediate verification.\r\n\r\n"
    b"Please visit:\r\n"
    b"http://corp-security.example-login.test/verify\r\n\r\n"
    b"Failure to verify may result in temporary account suspension.\r\n\r\n"
    b"Regards,\r\n"
    b"IT Support Team\r\n"
)

TM_014_LOGIN_LOGS = (
    b"timestamp,user,ip_address,location,event,status\n"
    b"2026-12-10 08:55:00,arjun.mehta,192.168.1.15,Delhi,Successful Login,Success\n"
    b"2026-12-10 09:21:00,arjun.mehta,103.45.67.89,Mumbai,Login Attempt,Failed\n"
    b"2026-12-10 09:23:00,arjun.mehta,103.45.67.89,Mumbai,Login,Success\n"
    b"2026-12-10 09:28:00,arjun.mehta,103.45.67.89,Mumbai,Mailbox Access,Success\n"
    b"2026-12-10 09:42:00,arjun.mehta,192.168.1.15,Delhi,Password Reset,Success\n"
)

TM_014_STATEMENT = (
    b"Statement ID: ST-014\n"
    b"Date: 2026-12-10\n\n"
    b"I, Arjun Mehta, received an email claiming to be from\n"
    b"the IT Support Team at approximately 09:14 AM.\n\n"
    b"I clicked the verification link but did not knowingly\n"
    b"share my password.\n\n"
    b"At approximately 09:40 AM, I noticed unusual activity\n"
    b"in my corporate mailbox.\n\n"
    b"I immediately reset my password.\n\n"
    b"I do not recognise the Mumbai login activity.\n"
)

TM_014_CHAT = (
    b"2026-12-10 09:18:00\n"
    b"Neha Sharma: Arjun, did you receive an account\n"
    b"verification email today?\n\n"
    b"2026-12-10 09:19:00\n"
    b"Arjun Mehta: Yes, it looked like an official IT email.\n\n"
    b"2026-12-10 09:20:00\n"
    b"Neha Sharma: Please confirm with IT before clicking\n"
    b"any links.\n\n"
    b"2026-12-10 09:35:00\n"
    b"Arjun Mehta: I think someone accessed my mailbox.\n"
)

TM_014_INCIDENT_REPORT = (
    b"Incident Reference: IR-2026-014\n"
    b"Reported by: Neha Sharma\n"
    b"Affected Employee: Arjun Mehta\n\n"
    b"Incident Date: 10 December 2026\n\n"
    b"Summary:\n"
    b"An employee reported a suspicious verification email\n"
    b"and possible unauthorised mailbox access.\n\n"
    b"IT records indicate:\n"
    b"- Suspicious email received at 09:14.\n"
    b"- Failed login from 103.45.67.89 at 09:21.\n"
    b"- Successful login from the same IP at 09:23.\n"
    b"- Mailbox accessed at 09:28.\n"
    b"- Password reset recorded at 09:42.\n\n"
    b"Investigation status: Under Review.\n"
)

TM_014_NETWORK = (
    b"timestamp,source_ip,destination,user,activity\n"
    b"2026-12-10 09:23:00,103.45.67.89,mail-server,arjun.mehta,Authentication\n"
    b"2026-12-10 09:28:00,103.45.67.89,mail-server,arjun.mehta,Mailbox Read\n"
    b"2026-12-10 09:31:00,103.45.67.89,mail-server,arjun.mehta,Mailbox Search\n"
    b"2026-12-10 09:33:00,103.45.67.89,mail-server,arjun.mehta,Session Activity\n"
)


def test_tm_2026_014_end_to_end_forensic_validation(client):
    # Customize investigator identity in profile so no hardcoded "Lead Investigator" is used
    client.put(
        "/api/profile",
        json={"workspace_name": "Cyber Response Desk", "role": "DFIR Analyst"},
    )

    inv_res = client.post(
        "/api/investigations",
        json={"id": "TM-2026-014", "title": "Suspected Phishing & Mailbox Access"},
    )
    assert inv_res.status_code == 201

    files = [
        ("files", ("email_01.eml", TM_014_EMAIL, "message/rfc822")),
        ("files", ("login_logs.csv", TM_014_LOGIN_LOGS, "text/csv")),
        ("files", ("employee_statement.txt", TM_014_STATEMENT, "text/plain")),
        ("files", ("internal_chat.txt", TM_014_CHAT, "text/plain")),
        ("files", ("incident_report.txt", TM_014_INCIDENT_REPORT, "text/plain")),
        ("files", ("network_events.csv", TM_014_NETWORK, "text/csv")),
    ]
    up = client.post("/api/evidence/upload", data={"investigation_id": "TM-2026-014"}, files=files)
    assert up.status_code == 201
    uploaded = {item["original_filename"]: item for item in up.json()}
    assert len(uploaded) == 6

    # Verify EML header parsing handles leading blank line cleanly
    eml_prev = client.get(f"/api/evidence/{uploaded['email_01.eml']['id']}/preview").json()
    assert eml_prev["evidence"]["metadata_json"]["from"].startswith("IT Support")
    assert eml_prev["evidence"]["metadata_json"]["to"] == "arjun.mehta@example.com"
    assert set(eml_prev["evidence"]["metadata_json"]["missing_transport_headers"]) >= {"Message-ID", "Received"}

    run1 = client.post("/api/analysis/TM-2026-014/run")
    assert run1.status_code == 200
    summary1 = run1.json()

    # 1. Entity extraction cleanliness across all files
    chat_prev = client.get(f"/api/evidence/{uploaded['internal_chat.txt']['id']}/preview").json()
    chat_ents = {(e["entity_type"], e["normalized_value"]) for r in chat_prev["records"] for e in r["entities_json"]}
    assert ("PERSON", "neha sharma") in chat_ents
    assert ("PERSON", "arjun mehta") in chat_ents

    net_prev = client.get(f"/api/evidence/{uploaded['network_events.csv']['id']}/preview").json()
    net_ent_vals = {e["value"] for r in net_prev["records"] for e in r["entities_json"]}
    assert "103.45.67.89" in net_ent_vals
    assert "Mailbox Read" not in net_ent_vals
    assert "Session Activity" not in net_ent_vals

    # 2. ChronoTrace timeline: all 12 expected event times in UTC, deduplicated, non-100% completeness with missing ts
    tl = client.get("/api/timeline/TM-2026-014").json()
    assert tl["missing_timestamp_count"] >= 2  # Undated employee statements / incident summary lines
    utc_hhmm = {
        e["normalized_timestamp"][11:16]
        for e in tl["events"]
        if e["normalized_timestamp"] is not None
    }
    # Expected 12 incident times (IST - 05:30 => UTC):
    # 08:55->03:25, 09:14->03:44, 09:18->03:48, 09:19->03:49, 09:20->03:50, 09:21->03:51,
    # 09:23->03:53, 09:28->03:58, 09:31->04:01, 09:33->04:03, 09:35->04:05, 09:42->04:12
    expected_utc = {"03:25", "03:44", "03:48", "03:49", "03:50", "03:51", "03:53", "03:58", "04:01", "04:03", "04:05", "04:12"}
    assert expected_utc <= utc_hhmm
    # Same-minute multi-file events must not be counted repeatedly (only 1 event at 03:53Z, 03:58Z, 03:44Z)
    dated_hhmm_list = [e["normalized_timestamp"][11:16] for e in tl["events"] if e["normalized_timestamp"]]
    assert dated_hhmm_list.count("03:53") == 1
    assert dated_hhmm_list.count("03:58") == 1
    assert dated_hhmm_list.count("03:44") == 1

    sc = tl["insights"]["sequence_completeness"]
    assert sc["timestamp_completeness_ratio"] < 1.0
    assert sc["completeness_ratio"] < 1.0
    assert "formula" in sc
    assert len(tl["insights"]["corroborated_events"]) >= 4

    # 3. EvidenceX checks & deterministic deduplication
    con = client.get("/api/consistency/TM-2026-014").json()
    assert con["total_findings"] >= 6
    assert "ENTITY_MISMATCH" in con["by_type"]
    assert "CONFLICTING_STATEMENTS" in con["by_type"]
    assert "METADATA_DISCREPANCY" in con["by_type"]
    assert "MISSING_INFORMATION" in con["by_type"]
    assert "TIMESTAMP_MISMATCH" in con["by_type"]

    groups = client.get("/api/verification/TM-2026-014/groups").json()
    con_groups = [g for g in groups if g["group_type"] == "CONSISTENCY_FINDING"]
    assert con_groups == []  # Distinct findings across rows/files remain separate

    # 4. ECVE Levels 1, 2, 3 and non-hardcoded reviewer persistence + audit trail
    ver = client.get("/api/verification/TM-2026-014").json()
    assert len(ver["observed_facts"]) >= 15
    assert len(ver["correlated_findings"]) >= 10
    assert len(ver["investigative_hypotheses"]) >= 6

    obs0 = ver["observed_facts"][0]
    assert "explicit_statement" in obs0["score_breakdown_json"]
    assert "machine_extracted_entities" in obs0["score_breakdown_json"]

    hyp0 = ver["investigative_hypotheses"][0]
    assert hyp0["score_breakdown_json"].get("guilt_probability_assigned") is False
    assert "unverified_assumptions" in hyp0["score_breakdown_json"]

    # Review workflow across Accept, Reject, Inconclusive, Confirm Flag, Dismiss + custom reviewer & notes
    ecve_target = ver["correlated_findings"][0]["id"]
    r_acc = client.post(
        f"/api/verification/{ecve_target}/review",
        json={"review_status": "ACCEPTED", "reviewer_notes": "IP verified", "reviewer": "Lead Investigator", "target_type": "ECVE_FINDING"},
    )
    assert r_acc.status_code == 200
    r_inc = client.post(
        f"/api/verification/{ecve_target}/review",
        json={"review_status": "INCONCLUSIVE", "reviewer_notes": "Need VPN log", "reviewer": "Inspector Rao", "target_type": "ECVE_FINDING"},
    )
    assert r_inc.status_code == 200
    r_rej = client.post(
        f"/api/verification/{ver['correlated_findings'][1]['id']}/review",
        json={"review_status": "REJECTED", "reviewer_notes": "Coincidental timing", "reviewer": "Inspector Rao", "target_type": "ECVE_FINDING"},
    )
    assert r_rej.status_code == 200

    cf_items = con["findings"]
    r_confirm = client.post(
        f"/api/verification/{cf_items[0]['id']}/review",
        json={"review_status": "ACCEPTED", "reviewer_notes": "Confirmed IP shift", "reviewer": "Inspector Rao", "target_type": "CONSISTENCY_FINDING"},
    )
    assert r_confirm.status_code == 200
    r_dismiss = client.post(
        f"/api/verification/{cf_items[1]['id']}/review",
        json={"review_status": "REJECTED", "reviewer_notes": "Dismissed benign delta", "reviewer": "Inspector Rao", "target_type": "CONSISTENCY_FINDING"},
    )
    assert r_dismiss.status_code == 200

    ver_after_rev = client.get("/api/verification/TM-2026-014").json()
    audits = ver_after_rev["audit_logs"]
    assert len(audits) == 5
    # Verify "Lead Investigator" resolved to authenticated investigator identity, and previous decision wasn't lost in audit log
    reviewers = {a["reviewer"] for a in audits}
    assert "Test Investigator" in reviewers
    assert "Inspector Rao" in reviewers
    transitions = {(a["previous_status"], a["new_status"]) for a in audits if a["target_id"] == ecve_target}
    assert ("PENDING", "ACCEPTED") in transitions
    assert ("ACCEPTED", "INCONCLUSIVE") in transitions

    # 5. Re-running analysis must not multiply findings or wipe prior investigator review decisions
    run2 = client.post("/api/analysis/TM-2026-014/run")
    assert run2.status_code == 200
    summary2 = run2.json()
    assert summary2["timeline_events_created"] == summary1["timeline_events_created"]
    assert summary2["consistency_findings_created"] == summary1["consistency_findings_created"]

    ver_rerun = client.get("/api/verification/TM-2026-014").json()
    matching_rev = [f for f in ver_rerun["correlated_findings"] if f["review_status"] == "INCONCLUSIVE"]
    assert len(matching_rev) == 1
    assert matching_rev[0]["reviewer_notes"] == "Need VPN log"

    # 6. Geolocation wording guardrail check
    ip_shift = [f for f in con["findings"] if f["inconsistency_type"] == "ENTITY_MISMATCH"][0]
    assert "indicator requiring verification" in ip_shift["explanation"].lower()
    assert "never proof of physical location" in ip_shift["explanation"].lower()

    # 7. Deleting an evidence file clears stale findings, keeps provenance & audit history, and supports PDF report generation
    net_ev_id = uploaded["network_events.csv"]["id"]
    del_res = client.delete(f"/api/evidence/{net_ev_id}")
    assert del_res.status_code == 204
    con_after_del = client.get("/api/consistency/TM-2026-014").json()
    assert all(
        f["record_a_evidence_id"] != net_ev_id and f["record_b_evidence_id"] != net_ev_id
        for f in con_after_del["findings"]
    )
    prov_after_del = client.get("/api/provenance/TM-2026-014").json()
    assert any(e["action_type"] == "EVIDENCE_DELETED" for e in prov_after_del["events"])
    ver_after_del = client.get("/api/verification/TM-2026-014").json()
    assert len(ver_after_del["audit_logs"]) == 5

    dash = client.get("/api/dashboard").json()
    inv_info = client.get("/api/investigations/TM-2026-014").json()
    assert dash["uploaded_evidence_files"] == 5
    assert inv_info["evidence_count"] == 5
    assert dash["timeline_events"] == client.get("/api/timeline/TM-2026-014").json()["total_events"]

    rep_res = client.post("/api/reports/TM-2026-014/generate")
    assert rep_res.status_code == 200
    assert rep_res.headers["content-type"] == "application/pdf"
    assert rep_res.content.startswith(b"%PDF-")

    # 8. Separate authenticated client session on the same DB verifies persistence across requests/restarts
    with client.__class__(client.app, headers=client.headers) as client2:
        ver_reloaded = client2.get("/api/verification/TM-2026-014").json()
        assert len(ver_reloaded["audit_logs"]) == 5
        tl_reloaded = client2.get("/api/timeline/TM-2026-014").json()
        assert tl_reloaded["total_events"] == dash["timeline_events"]


def test_ecve_low_overlap_single_signal_stays_weak():
    rec_a = EvidenceRecord(
        id="R1",
        investigation_id="INV-W",
        evidence_id="E1",
        source_filename="a.txt",
        record_index=0,
        page_or_row="Line 1",
        timestamp_raw="2026-12-10 09:00:00",
        timestamp_normalized=datetime(2026, 12, 10, 3, 30, tzinfo=timezone.utc),
        content="Notice logged.",
        structured_json={},
        entities_json=[],
    )
    rec_b = EvidenceRecord(
        id="R2",
        investigation_id="INV-W",
        evidence_id="E2",
        source_filename="b.txt",
        record_index=0,
        page_or_row="Line 1",
        timestamp_raw="2026-12-10 09:05:00",
        timestamp_normalized=datetime(2026, 12, 10, 3, 35, tzinfo=timezone.utc),
        content="Reminder viewed.",
        structured_json={},
        entities_json=[],
    )
    findings = build_ecve_findings(
        "INV-W",
        [rec_a, rec_b],
        [
            {
                "record_a": rec_a,
                "record_b": rec_b,
                "combined_score": 0.39,
                "methods": ["semantic_similarity (0.43)"],
                "entity_matches": [],
                "breakdown": {"semantic_E": 0.35, "entity_M": 0.0, "temporal_T": 0.98},
            }
        ],
        [],
        [],
    )
    corr = [f for f in findings if f.ecve_level == "CORRELATED_FINDING"][0]
    assert corr.score_breakdown_json["signal_agreement_count"] == 1
    assert corr.uncertainty_indicator == "HIGH_UNCERTAINTY"
    assert corr.score_breakdown_json["correlation_strength"] == "WEAK_SINGLE_SIGNAL"
    assert "weak" in corr.extracted_information.lower()
    assert "not strong corroboration" in corr.extracted_information.lower()
