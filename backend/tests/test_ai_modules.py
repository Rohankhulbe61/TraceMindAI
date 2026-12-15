"""Tests verifying ML/NLP integration across ChronoTrace, EvidenceX, Gaps, ER, Dedup, NL Search, ECVE, Narrative, and Readiness."""

from datetime import datetime, timezone

from app.models.entities import (
    ConsistencyFinding,
    ECVEFinding,
    EvidenceFile,
    EvidenceRecord,
    ExtractedEntity,
    Investigation,
)
from app.services.ai_models import extract_nlp_signals, rank_salient_records_lexrank_mmr
from app.services.consistency_service import _extract_numeric_amounts, analyze_consistency
from app.services.deduplication_service import build_finding_groups
from app.services.entity_service import extract_entities_for_record
from app.services.narrative_service import build_investigation_narrative
from app.services.readiness_service import compute_readiness_assessment
from app.services.timeline_service import build_advanced_timeline_insights, reconstruct_timeline
from app.services.verification_service import build_ecve_findings


def test_chronotrace_ai_event_classification_and_stage_inversion():
    ev1 = EvidenceFile(
        id="EV1",
        investigation_id="INV-AI-1",
        original_filename="note_a.txt",
        file_format="TXT",
        mime_type="text/plain",
        file_size=100,
        sha256_hash="1" * 64,
        original_path="a",
        working_path="a",
    )
    ev2 = EvidenceFile(
        id="EV2",
        investigation_id="INV-AI-1",
        original_filename="note_b.txt",
        file_format="TXT",
        mime_type="text/plain",
        file_size=100,
        sha256_hash="2" * 64,
        original_path="b",
        working_path="b",
    )
    # Paraphrased event with NO exact EVENT_KEYWORDS ("wired" -> relies on spaCy verb + ML classifier)
    r_paraphrase = EvidenceRecord(
        id="R1",
        investigation_id="INV-AI-1",
        evidence_id="EV1",
        source_filename="note_a.txt",
        record_index=0,
        page_or_row="Line 1",
        timestamp_raw=None,
        timestamp_normalized=None,
        timezone_detected="UNKNOWN",
        content="The finance officer wired funds from the corporate vault on Tuesday morning.",
        structured_json={},
        entities_json=[],
    )
    # Stage inversion within <45m: EXECUTION recorded 10 mins BEFORE INITIATION
    t_exec = datetime(2026, 5, 12, 10, 0, tzinfo=timezone.utc)
    t_init = datetime(2026, 5, 12, 10, 10, tzinfo=timezone.utc)
    r_exec = EvidenceRecord(
        id="R2",
        investigation_id="INV-AI-1",
        evidence_id="EV1",
        source_filename="note_a.txt",
        record_index=1,
        page_or_row="Line 2",
        timestamp_raw="2026-05-12T10:00:00Z",
        timestamp_normalized=t_exec,
        timezone_detected="UTC",
        content="Disbursement settled and funds credited for TXN-7701 to beneficiary account.",
        structured_json={},
        entities_json=[{"entity_type": "TRANSACTION_ID", "value": "TXN-7701", "normalized_value": "TXN-7701"}],
    )
    r_init = EvidenceRecord(
        id="R3",
        investigation_id="INV-AI-1",
        evidence_id="EV2",
        source_filename="note_b.txt",
        record_index=0,
        page_or_row="Line 1",
        timestamp_raw="2026-05-12T10:10:00Z",
        timestamp_normalized=t_init,
        timezone_detected="UTC",
        content="Customer sent email asking finance team to start wire request TXN-7701.",
        structured_json={},
        entities_json=[{"entity_type": "TRANSACTION_ID", "value": "TXN-7701", "normalized_value": "TXN-7701"}],
    )

    events = reconstruct_timeline("INV-AI-1", [ev1, ev2], [r_paraphrase, r_exec, r_init])
    assert len(events) == 3
    para_evt = next(e for e in events if e.record_id == "R1")
    assert para_evt.event_category == "TRANSACTION"
    assert para_evt.timestamp_status == "MISSING_TIMESTAMP"

    flagged = [e for e in events if e.timestamp_status == "DISCREPANCY_FLAGGED"]
    assert len(flagged) == 2
    assert "inversion" in (flagged[0].discrepancy_note or "").lower()

    insights = build_advanced_timeline_insights(events)
    assert "semantic_clusters" in insights
    assert insights["clustering_backend"] != "none"


def test_evidencex_ai_negation_scaled_amounts_and_semantic_conflict():
    # Verify double-negation guard + negation detection
    sig_neg = extract_nlp_signals("Rohan Verma did not authorize this wire disbursement.")
    assert sig_neg["is_negated_auth"] is True
    assert sig_neg["is_affirmed_auth"] is False

    sig_double = extract_nlp_signals("The transfer was not unauthorized according to audit.")
    assert sig_double["is_negated_auth"] is False

    # Verify scaled & spoken amount parsing
    r_amt_a = EvidenceRecord(
        id="RA",
        investigation_id="INV-AI-2",
        evidence_id="E1",
        source_filename="chat.txt",
        record_index=0,
        page_or_row="Line 1",
        content="Rohan Verma approved payment TXN-8800 for INR 25k immediately.",
        structured_json={},
        entities_json=[
            {"entity_type": "TRANSACTION_ID", "value": "TXN-8800", "normalized_value": "TXN-8800"},
            {"entity_type": "ACCOUNT_ID", "value": "ACC-5511", "normalized_value": "ACC-5511"},
        ],
    )
    r_amt_b = EvidenceRecord(
        id="RB",
        investigation_id="INV-AI-2",
        evidence_id="E2",
        source_filename="email.eml",
        record_index=0,
        page_or_row="Body 1",
        content="Rohan Verma did not authorize payment TXN-8800 for forty thousand rupees.",
        structured_json={},
        entities_json=[
            {"entity_type": "TRANSACTION_ID", "value": "TXN-8800", "normalized_value": "TXN-8800"},
            {"entity_type": "ACCOUNT_ID", "value": "ACC-5511", "normalized_value": "ACC-5511"},
        ],
    )
    amts_a = _extract_numeric_amounts(r_amt_a)
    assert any(v == 25000.0 for _, v in amts_a)

    # Cross-source conflict WITHOUT TXN ID (linked via ACCOUNT_ID + semantic embedding)
    r_sem_a = EvidenceRecord(
        id="RS1",
        investigation_id="INV-AI-2",
        evidence_id="E1",
        source_filename="chat.txt",
        record_index=1,
        page_or_row="Line 2",
        content="Finance confirmed the vendor payout on ACC-5511 was legitimately sanctioned.",
        structured_json={},
        entities_json=[{"entity_type": "ACCOUNT_ID", "value": "ACC-5511", "normalized_value": "ACC-5511"}],
    )
    r_sem_b = EvidenceRecord(
        id="RS2",
        investigation_id="INV-AI-2",
        evidence_id="E2",
        source_filename="email.eml",
        record_index=1,
        page_or_row="Body 2",
        content="Account holder disputed the vendor payout on ACC-5511 and stated it was never approved.",
        structured_json={},
        entities_json=[{"entity_type": "ACCOUNT_ID", "value": "ACC-5511", "normalized_value": "ACC-5511"}],
    )

    findings = analyze_consistency("INV-AI-2", [], [r_amt_a, r_amt_b, r_sem_a, r_sem_b], [])
    types = {f.inconsistency_type for f in findings}
    assert "CONFLICTING_STATEMENTS" in types
    assert len([f for f in findings if f.inconsistency_type == "CONFLICTING_STATEMENTS"]) >= 2


def test_nl_search_ai_intent_routing_and_semantic_ranking(client):
    client.post("/api/investigations", json={"id": "AI-NL-CASE", "title": "AI NL Routing Case"})
    ev1 = (
        b"From: r.mehta@corp.local\r\n"
        b"To: finance@corp.local\r\n"
        b"Date: Tue, 12 May 2026 10:00:00 +0000\r\n"
        b"Subject: Wire Approval\r\n\r\n"
        b"Rahul Mehta approved TXN-6100 on ACC-6100 for INR 50,000. Please check the enclosed wire voucher."
    )
    ev2 = (
        b"timestamp,transaction_id,account_id,amount,status\n"
        b"2026-05-12T10:15:00Z,TXN-6100,ACC-6100,INR 75000,pending\n"
    )
    ev3 = b"[2026-05-12T10:20:00Z] R. Mehta: I never authorized TXN-6100 on ACC-6100.\n"

    up = client.post(
        "/api/evidence/upload",
        data={"investigation_id": "AI-NL-CASE"},
        files=[
            ("files", ("mail.eml", ev1, "message/rfc822")),
            ("files", ("ledger.csv", ev2, "text/csv")),
            ("files", ("chat.txt", ev3, "text/plain")),
        ],
    )
    assert up.status_code == 201
    run = client.post("/api/analysis/AI-NL-CASE/run").json()
    assert "sentence-transformers" in run["embedding_backend"] or "tfidf" in run["embedding_backend"]

    # Query phrased WITHOUT exact keywords like "gap" or "inconsistency"
    nl_conflict = client.get(
        "/api/search/AI-NL-CASE/nl",
        params={"q": "Are there contradicting claims or disagreeing figures across files?"},
    ).json()
    assert nl_conflict["applied_filters"]["top_ml_intent"] == "CONSISTENCY_FINDINGS"
    assert any(r["result_type"] == "CONSISTENCY_FINDING" for r in nl_conflict["results"])

    nl_gaps = client.get(
        "/api/search/AI-NL-CASE/nl",
        params={"q": "What proof or supporting documents are missing?"},
    ).json()
    assert nl_gaps["applied_filters"]["top_ml_intent"] == "EVIDENCE_GAPS"
    assert any(r["result_type"] == "EVIDENCE_GAP" for r in nl_gaps["results"])

    # Verify ECVE graph hypothesis, Narrative LexRank synthesis, and ML Readiness via API
    ver = client.get("/api/verification/AI-NL-CASE").json()
    assert len(ver["investigative_hypotheses"]) >= 1

    nar = client.get("/api/narrative/AI-NL-CASE").json()
    assert "Executive Synthesis" in nar["edited_summary"]
    assert "LexRank+MMR" in nar["edited_summary"]

    rdy = client.get("/api/readiness/AI-NL-CASE").json()
    assert all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in rdy["factors_json"].values())
    assert "ml_predicted_score" in rdy["factors_json"]


def test_ecve_dedup_narrative_lexrank_and_ml_readiness():
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from app.database import Base

    engine = create_engine("sqlite:///:memory:", future=True)
    Base.metadata.create_all(bind=engine)
    SessionLocal = sessionmaker(bind=engine, future=True)
    db_session = SessionLocal()

    inv = Investigation(id="INV-AI-3", title="AI Synthesis Case", description="Test")
    db_session.add(inv)
    db_session.flush()

    # LexRank + MMR salience selection returns unique indices bounded by top_k
    salient_idx, ranker_backend = rank_salient_records_lexrank_mmr(
        [
            "Wire transfer TXN-100 initiated for INR 50,000 to vendor.",
            "Wire transfer TXN-100 submitted for INR 50,000 to vendor.",
            "VPN authentication logged from IP 198.51.100.12 at 08:55 UTC.",
            "User disputed TXN-100 claiming account compromise.",
        ],
        top_k=3,
    )
    assert len(salient_idx) == 3
    assert len(set(salient_idx)) == 3
    assert "LexRank+MMR" in ranker_backend

    # Semantic deduplication clusters paraphrased consistency flags
    cf1 = ConsistencyFinding(
        id="CF1",
        investigation_id="INV-AI-3",
        inconsistency_type="CONFLICTING_STATEMENTS",
        title="Conflicting authorization status reported for TXN-100",
        explanation="Email approves TXN-100 whereas chat disputes authorization of TXN-100.",
        severity="HIGH",
        uncertainty_indicator="MODERATE",
        record_a_id="R1",
        record_a_evidence_id="E1",
        record_a_source="mail.eml",
        record_a_location="Body 1",
        record_a_summary="Approved TXN-100",
        record_b_id="R2",
        record_b_evidence_id="E2",
        record_b_source="chat.txt",
        record_b_location="Line 1",
        record_b_summary="Disputed TXN-100",
        matching_methodology="AI stance",
    )
    cf2 = ConsistencyFinding(
        id="CF2",
        investigation_id="INV-AI-3",
        inconsistency_type="CONFLICTING_STATEMENTS",
        title="Opposing authorization stance detected on TXN-100",
        explanation="Email approves TXN-100 while chat log disputes authorization of TXN-100.",
        severity="HIGH",
        uncertainty_indicator="MODERATE",
        record_a_id="R3",
        record_a_evidence_id="E1",
        record_a_source="mail.eml",
        record_a_location="Body 2",
        record_a_summary="Sanctioned TXN-100",
        record_b_id="R4",
        record_b_evidence_id="E2",
        record_b_source="chat.txt",
        record_b_location="Line 2",
        record_b_summary="Never authorized TXN-100",
        matching_methodology="AI stance",
    )
    groups = build_finding_groups(db_session, "INV-AI-3", [], [cf1, cf2])
    assert len(groups) == 1
    assert set(groups[0].member_finding_ids_json) == {"CF1", "CF2"}

    # ML Readiness factors_json stays strictly numeric (for frontend Record<string, number>)
    rdy = compute_readiness_assessment(
        db_session,
        "INV-AI-3",
        evidence_files=[],
        timeline_events=[],
        consistency_findings=[cf1],
        ecve_findings=[],
        entity_candidates=[],
        evidence_gaps=[],
    )
    assert rdy.readiness_level == "SIGNIFICANT_EVIDENCE_GAPS"
    assert all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in rdy.factors_json.values())
    assert "ml_predicted_score" in rdy.factors_json
    assert "sklearn" in rdy.explanation or "linear" in rdy.explanation


def test_lean_runtime_fallback_safety(monkeypatch):
    from app.services import embedding_service, entity_service
    from app.services.ai_models import CHRONOTRACE_EXEMPLARS, classify_domain_text

    monkeypatch.setattr(embedding_service, "_ST_MODEL", None)
    monkeypatch.setattr(embedding_service, "_ST_STATUS", "tfidf-fallback (test)")
    monkeypatch.setattr(entity_service, "_SPACY_NLP", None)
    monkeypatch.setattr(entity_service, "_SPACY_STATUS", "forensic_regex_fallback")

    lbl, conf, probs, backend = classify_domain_text(
        "chronotrace_category",
        CHRONOTRACE_EXEMPLARS,
        "User logged in via VPN MFA token from remote host.",
    )
    assert lbl == "AUTHENTICATION"
    assert conf > 0.25
    assert "tfidf" in backend
    sig = extract_nlp_signals("Rohan never approved this transfer.")
    assert sig["is_negated_auth"] is True

    # Simulate Vercel lean Python Lambda without numpy/scipy where nx.pagerank raises ModuleNotFoundError
    import networkx as nx

    def _fail_pagerank(*args, **kwargs):
        raise ModuleNotFoundError("No module named 'numpy'")

    monkeypatch.setattr(nx, "pagerank", _fail_pagerank)
    idxs, rank_backend = rank_salient_records_lexrank_mmr(
        [
            "Wire transfer TXN-2048 initiated from finance workstation.",
            "Wire transfer TXN-2048 approved and submitted on finance workstation.",
            "Server access log recorded HTTP POST login from remote gateway.",
        ],
        top_k=2,
    )
    assert len(idxs) == 2
    assert rank_backend.startswith("LexRank+MMR(")
