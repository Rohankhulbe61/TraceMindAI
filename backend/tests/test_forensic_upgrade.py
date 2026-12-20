from tests.test_synthetic_hard import _load_fixture, DATASET_PATH
from app.services.structured_correlation_service import build_incident_hypotheses


def test_no_intrusion_from_empty_findings():
    assert build_incident_hypotheses([], [], {}) == []


def test_mixed(client):
    raw, _ = _load_fixture()
    assert client.post("/api/investigations", json={"id": "TM-MIX", "title": "Mixed sources"}).status_code == 201
    response = client.post("/api/evidence/upload", data={"investigation_id": "TM-MIX"},
                           files=[("files", (DATASET_PATH.name, raw, "text/plain")),
                                  ("files", ("note.txt", b"I did not approve payment REF-55772 on 2026-01-01.", "text/plain"))])
    assert response.status_code == 201
    run = client.post("/api/analysis/TM-MIX/run")
    assert run.status_code == 200, run.text
    result = client.get("/api/reports/TM-MIX/results.json").json()
    assert result["distinct_event_count"] == 2165
    assert run.json()["records_analyzed"] > 2165


def test_conflicting_references_and_semantics_alone(monkeypatch):
    from app.services import correlation_service as service
    from app.models.entities import EvidenceRecord
    monkeypatch.setattr(service, "ensure_record_embeddings", lambda records: ([{"term": 1.0}]*len(records), "stub"))
    rows = [EvidenceRecord(id=str(i), evidence_id=str(i), content="Identical",
                           structured_json={}, entities_json=[]) for i in range(2)]
    assert not service.discover_cross_source_correlations(rows)[0]
    for i, row in enumerate(rows):
        row.structured_json = {"transaction_id": str(i), "session_id": "shared"}
    assert not service.discover_cross_source_correlations(rows)[0]
    rows[1].structured_json = rows[0].structured_json
    assert service.discover_cross_source_correlations(rows)[0]


def test_missing_baseline(monkeypatch, tmp_path):
    from app.services import ai_models
    with monkeypatch.context() as patch:
        patch.setattr(ai_models, "__file__", str(tmp_path/"model.py"))
        ai_models._baseline.cache_clear()
        assert ai_models._baseline() == {}
    ai_models._baseline.cache_clear()
    assert ai_models._baseline()["version"] == "legacy-v1"


def test_case_splits():
    import random
    from training.generate import sample
    rng = random.Random(42)
    sets = {}
    for i in range(200):
        row = sample("correlation", i, rng)
        for key in ("case", "family", "generator"):
            assert sets.setdefault((key, row[key]), row["split"]) == row["split"]


def test_feedback_requires_owner_and_authorization(test_ctx):
    import pytest
    from training.feedback import reviewed_rows
    client = test_ctx["client"]
    assert client.post("/api/investigations", json={"id": "TM-REV", "title": "Review scope"}).status_code == 201
    with test_ctx["SessionLocal"]() as db:
        args = (db, test_ctx["investigator_uid"], "TM-REV", b"x"*32)
        with pytest.raises(PermissionError):
            list(reviewed_rows(*args))
        with pytest.raises(PermissionError):
            list(reviewed_rows(db, "other", "TM-REV", b"x"*32, authorized=True))
        assert list(reviewed_rows(*args, authorized=True)) == []
