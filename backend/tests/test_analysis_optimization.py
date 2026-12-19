from datetime import timezone
from types import SimpleNamespace

from app.services import correlation_service
from app.services.entity_service import extract_entities_for_record
from app.services.extraction_service import _extract_txt


def test_wrapped_events_share_a_physical_line_without_sharing_a_timestamp(tmp_path):
    path = tmp_path / "events.txt"
    text = (
        "Header\n\n[2026-01-01T12:00:00Z] event_id=A source=EDR\n"
        "user=alice [2026-01-01T12:01:00+00:00]\nevent_id=B source=VPN\n\nAnalyst notes"
    )
    path.write_text(text, encoding="utf-8")
    full, _, records = _extract_txt(path)
    assert full == text
    header, first, second, notes = records
    assert (header["content"], notes["content"]) == ("Header", "Analyst notes")
    assert [r["structured_json"]["log_event_id"] for r in (first, second)] == ["A", "B"]
    assert [r["page_or_row"] for r in (first, second)] == ["Lines 3-4", "Lines 4-5"]
    assert first["content"].endswith("user=alice")
    assert second["timestamp_normalized"].astimezone(timezone.utc).minute == 1


def test_single_file_keeps_embedding_cache_without_pair_scoring(monkeypatch):
    records = [SimpleNamespace(evidence_id="file") for _ in range(2)]
    monkeypatch.setattr(correlation_service, "ensure_record_embeddings", lambda rows: ([], "cached-model"))
    def unexpected(*args):
        raise AssertionError("same-file pairs cannot yield cross-source findings")
    monkeypatch.setattr(correlation_service, "pairwise_cosine_matrix", unexpected)
    assert correlation_service.discover_cross_source_correlations(records) == ([], "cached-model")


def test_explicit_event_id_is_not_a_person(monkeypatch):
    from app.services import entity_service
    text = "event_id=EVT-001 reporter Jane"
    spans = [SimpleNamespace(text=value, start_char=text.index(value), end_char=text.index(value) + len(value),
                             label_="PERSON") for value in ("EVT-001", "Jane")]
    monkeypatch.setattr(entity_service, "get_spacy_nlp", lambda: (SimpleNamespace(has_pipe=lambda _: True), "test"))
    entities, _ = extract_entities_for_record(text, {"log_event_id": "EVT-001"}, doc=SimpleNamespace(ents=spans))
    assert [e["value"] for e in entities] == ["Jane"]


def test_weighted_character_scores_match_expanded_pair_corpus():
    from itertools import combinations
    from app.services.ai_models import compute_char_ngram_similarities
    from app.services.entity_resolution_service import _canonical_name, _character_similarity

    nodes = [{"entity_type": t, "value": v} for t, v in [
        ("PERSON", "R. Shah"), ("EMAIL", "r.shah@example.test"), ("PERSON", "Ravi Shah"),
        ("DATE", "Dec 20"), ("DATE", "Dec 21"), ("ACCOUNT_ID", "ACC-123"),
    ]]
    pairs = [(i, j) for i, j in combinations(range(len(nodes)), 2)
             if nodes[i]["entity_type"] == nodes[j]["entity_type"]
             or {nodes[i]["entity_type"], nodes[j]["entity_type"]} == {"PERSON", "EMAIL"}]
    names = [_canonical_name(node["value"].split("@")[0]) for node in nodes]
    expanded = compute_char_ngram_similarities([(names[i], names[j]) for i, j in pairs])
    lookup = _character_similarity(nodes)
    for (i, j), expected in zip(pairs, expanded):
        if nodes[i]["entity_type"] != "DATE":
            assert abs(lookup(i, j) - expected) < 1e-8


def test_machine_log_extracts_clean_user_and_ignores_cidr_and_kv_noise():
    text = (
        "[2026-12-18T12:01:20+00:00] event_id=EVT-00363 source=Mail-Audit "
        "type=VPN_CONNECT severity=WARN message=\"VPN connection established\" "
        "user=finance.user src_ip=185.199.110.42 assigned_ip=10.20.9.77"
    )
    entities, _ = extract_entities_for_record(text, {"log_event_id": "EVT-00363"}, "Lines 1-3")
    by_type = {}
    for ent in entities:
        by_type.setdefault(ent["entity_type"], set()).add(ent["value"])
    assert by_type.get("PERSON") == {"finance.user"}
    assert by_type.get("IP_ADDRESS") == {"185.199.110.42", "10.20.9.77"}
    assert not any("=" in v or "INFO" in v or "PROCESS" in v for vals in by_type.values() for v in vals)

    cidr_ents, _ = extract_entities_for_record("Benign internal subnet: 10.20.0.0/16", {}, "Line 1")
    assert all(e["value"] != "10.20.0.0" for e in cidr_ents if e["entity_type"] == "IP_ADDRESS")


def test_dataset_framing_headers_do_not_create_undated_timeline_events(tmp_path):
    from app.models.entities import EvidenceFile, EvidenceRecord
    from app.services.timeline_service import reconstruct_timeline

    path = tmp_path / "dataset.txt"
    path.write_text(
        "TRACEMIND AI — SYNTHETIC FORENSIC TEST DATASET Dataset ID: TM-1\n\n"
        "INVESTIGATION SCENARIO An employee account may have been accessed.\n\n"
        "EVENT RECORDS\n\n"
        "[2026-12-18T12:02:00+00:00] event_id=EVT-00364 source=VPN type=DATA_TRANSFER "
        "severity=WARN message=\"Outbound transfer recorded\" user=finance.user "
        "dst_ip=185.199.110.42 bytes=13687156 protocol=HTTPS\n\n"
        "ANALYST NOTES 1. Compare timestamps.\n\nEND OF SYNTHETIC DATASET\n",
        encoding="utf-8",
    )
    _, _, raw_recs = _extract_txt(path)
    ev = EvidenceFile(
        id="EV-LOG", investigation_id="INV-LOG", original_filename="dataset.txt",
        file_format="TXT", mime_type="text/plain", file_size=100, sha256_hash="a" * 64,
        original_path="a", working_path="b",
    )
    recs = [
        EvidenceRecord(
            id=f"R-{r['record_index']}", investigation_id="INV-LOG", evidence_id="EV-LOG",
            source_filename="dataset.txt", record_index=r["record_index"], page_or_row=r["page_or_row"],
            timestamp_raw=r["timestamp_raw"], timestamp_normalized=r["timestamp_normalized"],
            timezone_detected=r["timezone_detected"], content=r["content"],
            structured_json=r["structured_json"], entities_json=[],
        )
        for r in raw_recs
    ]
    events = reconstruct_timeline("INV-LOG", [ev], recs)
    assert len(events) == 1
    assert events[0].event_category == "SYSTEM_LOG"
    assert events[0].timestamp_status == "VALID"


def test_private_subnet_and_assigned_vpn_ip_do_not_trigger_false_ip_shift():
    from datetime import datetime
    from app.models.entities import EvidenceRecord
    from app.services.consistency_service import analyze_consistency

    r1 = EvidenceRecord(
        id="R1", investigation_id="INV-IP", evidence_id="EV1", source_filename="events.txt",
        record_index=0, page_or_row="Line 1", timestamp_raw="2026-12-18T08:00:00Z",
        timestamp_normalized=datetime(2026, 12, 18, 8, 0, tzinfo=timezone.utc),
        content="[2026-12-18T08:00:00Z] event_id=EVT-1 source=EDR type=VPN_CONNECT user=finance.user src_ip=10.20.1.14 assigned_ip=10.20.9.133",
        structured_json={"log_event_id": "EVT-1"},
        entities_json=[
            {"entity_type": "PERSON", "value": "finance.user", "normalized_value": "finance.user"},
            {"entity_type": "IP_ADDRESS", "value": "10.20.1.14", "normalized_value": "10.20.1.14"},
            {"entity_type": "IP_ADDRESS", "value": "10.20.9.133", "normalized_value": "10.20.9.133"},
        ],
    )
    r2 = EvidenceRecord(
        id="R2", investigation_id="INV-IP", evidence_id="EV1", source_filename="events.txt",
        record_index=1, page_or_row="Line 2", timestamp_raw="2026-12-18T08:05:00Z",
        timestamp_normalized=datetime(2026, 12, 18, 8, 5, tzinfo=timezone.utc),
        content="[2026-12-18T08:05:00Z] event_id=EVT-2 source=VPN type=AUTH_SUCCESS user=finance.user src_ip=10.20.4.11",
        structured_json={"log_event_id": "EVT-2"},
        entities_json=[
            {"entity_type": "PERSON", "value": "finance.user", "normalized_value": "finance.user"},
            {"entity_type": "IP_ADDRESS", "value": "10.20.4.11", "normalized_value": "10.20.4.11"},
        ],
    )
    r3 = EvidenceRecord(
        id="R3", investigation_id="INV-IP", evidence_id="EV1", source_filename="events.txt",
        record_index=2, page_or_row="Line 3", timestamp_raw="2026-12-18T12:00:00Z",
        timestamp_normalized=datetime(2026, 12, 18, 12, 0, tzinfo=timezone.utc),
        content="[2026-12-18T12:00:00Z] event_id=EVT-3 source=VPN type=AUTH_SUCCESS user=finance.user src_ip=185.199.110.42",
        structured_json={"log_event_id": "EVT-3"},
        entities_json=[
            {"entity_type": "PERSON", "value": "finance.user", "normalized_value": "finance.user"},
            {"entity_type": "IP_ADDRESS", "value": "185.199.110.42", "normalized_value": "185.199.110.42"},
        ],
    )
    findings = analyze_consistency("INV-IP", [], [r1, r2, r3], [])
    ip_shifts = [f for f in findings if f.inconsistency_type == "ENTITY_MISMATCH"]
    assert len(ip_shifts) == 2
    assert all("185.199.110.42" in f.title for f in ip_shifts)
    assert all("10.20.9.133" not in f.title for f in ip_shifts)


def test_er_weight_cache_matches_sklearn_predict_proba():
    from app.services import ai_models

    clf, _ = ai_models._get_er_classifier()
    if clf is None:
        return
    sample = dict(
        char_ngram_sim=0.71, token_jaccard=0.5, initial_match=1.0,
        context_sem_sim=0.64, shared_records_count=1, cross_source=True,
    )
    fast_score, _ = ai_models.score_entity_pair_ml(**sample)
    vec = [0.71, 0.5, 1.0, 0.64, 0.5, 1.0]
    expected = round(max(0.0, min(0.99, float(clf.predict_proba([vec])[0][1]))), 4)
    assert abs(fast_score - expected) < 1e-6


def test_domain_classifier_cache_and_timeline_api_reuse_embeddings(client, monkeypatch):
    from app.services import embedding_service

    client.post("/api/investigations", json={"id": "CACHE-CASE", "title": "Cache Verification"})
    files = [
        ("files", ("auth.csv", b"timestamp,user,ip_address,event,status\n2026-12-10 09:00:00,alice,10.0.0.5,Login,Success\n", "text/csv")),
        ("files", ("net.csv", b"timestamp,source_ip,user,activity\n2026-12-10 09:05:00,10.0.0.5,alice,Mailbox Read\n", "text/csv")),
    ]
    up = client.post("/api/evidence/upload", data={"investigation_id": "CACHE-CASE"}, files=files)
    assert up.status_code == 201
    ev_list = client.get("/api/evidence", params={"investigation_id": "CACHE-CASE"}).json()
    assert len(ev_list) == 2
    assert all(ev["record_count"] == 1 for ev in ev_list)

    run = client.post("/api/analysis/CACHE-CASE/run")
    assert run.status_code == 200

    dash = client.get("/api/dashboard").json()
    assert dash["uploaded_evidence_files"] == 2

    # If model is loaded, GET /api/timeline should reuse persisted EvidenceRecord embeddings
    # without calling model.encode for timeline event descriptions.
    model, _ = embedding_service.get_embedding_model()
    if model is not None:
        def fail_encode(*args, **kwargs):
            raise AssertionError("GET /api/timeline should reuse persisted embeddings")
        monkeypatch.setattr(model, "encode", fail_encode)

    tl = client.get("/api/timeline/CACHE-CASE")
    assert tl.status_code == 200
    assert tl.json()["total_events"] >= 1
