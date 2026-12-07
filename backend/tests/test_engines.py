"""Unit tests for TraceMind Core, ChronoTrace, EvidenceX, and ECVE logic."""

from datetime import datetime, timezone
from app.models.entities import EvidenceFile, EvidenceRecord
from app.services.consistency_service import analyze_consistency
from app.services.correlation_service import compute_hybrid_score, discover_cross_source_correlations
from app.services.entity_service import extract_entities_for_record
from app.services.timeline_service import reconstruct_timeline


def test_hybrid_score_handles_missing_temporal_explicitly():
    score, breakdown = compute_hybrid_score(
        semantic_e=0.80,
        entity_m=0.60,
        temporal_t=None,
        w_e=0.45,
        w_m=0.35,
        w_t=0.20,
    )
    assert breakdown["temporal_missing"] is True
    assert breakdown["temporal_T"] is None
    # Renormalized weights: 0.45/0.80 = 0.5625, 0.35/0.80 = 0.4375 -> 0.5625*0.8 + 0.4375*0.6 = 0.7125
    assert abs(score - 0.7125) < 0.01


def test_semantic_phrasing_correlation_across_sources():
    rec_a = EvidenceRecord(
        id="REC-A",
        investigation_id="INV-1",
        evidence_id="EVD-1",
        source_filename="email_a.eml",
        record_index=0,
        page_or_row="Body Paragraph 1",
        timestamp_raw="2026-03-14 10:30:00 IST",
        timestamp_normalized=datetime(2026, 3, 14, 5, 0, tzinfo=timezone.utc),
        content="A payment was initiated.",
        structured_json={},
        entities_json=[],
    )
    rec_b = EvidenceRecord(
        id="REC-B",
        investigation_id="INV-1",
        evidence_id="EVD-2",
        source_filename="chat_b.txt",
        record_index=0,
        page_or_row="Line 1",
        timestamp_raw="2026-03-14 10:45:00 IST",
        timestamp_normalized=datetime(2026, 3, 14, 5, 15, tzinfo=timezone.utc),
        content="A transfer request was submitted.",
        structured_json={},
        entities_json=[],
    )
    correlations, backend = discover_cross_source_correlations([rec_a, rec_b])
    assert len(correlations) == 1
    assert correlations[0]["semantic_e"] >= 0.40
    assert "tfidf" in backend or "sentence-transformers" in backend


def test_chronotrace_and_evidencex_discrepancies():
    ev_email = EvidenceFile(
        id="EVD-E",
        investigation_id="INV-1",
        original_filename="email_001.eml",
        file_format="EML",
        mime_type="message/rfc822",
        file_size=100,
        sha256_hash="a" * 64,
        original_path="a",
        working_path="b",
    )
    ev_csv = EvidenceFile(
        id="EVD-C",
        investigation_id="INV-1",
        original_filename="server_logs.csv",
        file_format="CSV",
        mime_type="text/csv",
        file_size=100,
        sha256_hash="b" * 64,
        original_path="c",
        working_path="d",
    )
    rec_email = EvidenceRecord(
        id="REC-1",
        investigation_id="INV-1",
        evidence_id="EVD-E",
        source_filename="email_001.eml",
        record_index=0,
        page_or_row="Body Paragraph 1",
        timestamp_raw="2026-03-14 10:30:00 IST",
        timestamp_normalized=datetime(2026, 3, 14, 5, 0, tzinfo=timezone.utc),
        timezone_detected="IST",
        content="Authorized TXN-2048 payment initiated for ₹25,000.",
        structured_json={},
    )
    rec_csv = EvidenceRecord(
        id="REC-2",
        investigation_id="INV-1",
        evidence_id="EVD-C",
        source_filename="server_logs.csv",
        record_index=0,
        page_or_row="Row 1",
        timestamp_raw="2026-03-14 09:00:00 IST",
        timestamp_normalized=datetime(2026, 3, 14, 3, 30, tzinfo=timezone.utc),
        timezone_detected="IST",
        content="Executed TXN-2048 disbursement for ₹35,000.",
        structured_json={},
    )
    rec_email.entities_json, _ = extract_entities_for_record(rec_email.content)
    rec_csv.entities_json, _ = extract_entities_for_record(rec_csv.content)

    tl = reconstruct_timeline("INV-1", [ev_email, ev_csv], [rec_email, rec_csv])
    assert any(e.timestamp_status == "DISCREPANCY_FLAGGED" for e in tl)

    con = analyze_consistency("INV-1", [ev_email, ev_csv], [rec_email, rec_csv], tl)
    types = {c.inconsistency_type for c in con}
    assert "TRANSACTION_MISMATCH" in types
    assert "TIMESTAMP_MISMATCH" in types
