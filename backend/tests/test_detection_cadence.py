from datetime import datetime, timedelta, timezone
from random import Random

import pytest

from app.services.structured_log_parser import parse_structured_log_text
from app.services.structured_intel_service import run_structured_log_pipeline
from tests.test_synthetic_hard import DATASET_PATH


@pytest.mark.parametrize("drop,jitter,label", [
    (False, False, "explained"), (True, False, "explained"), (False, True, "malicious")
])
def test_cadence(drop, jitter, label):
    rng = Random(23)
    time = datetime(2026, 1, 1, tzinfo=timezone.utc)
    rows = []
    for i in range(147 if jitter else 54):
        time += timedelta(seconds=rng.randint(1530, 2070) if jitter else 7200)
        if drop and i == 27:
            continue
        rows.append(f'[{time.isoformat()}] event_id=EVT-{i:05} source=Proxy type=PROXY_CONN '
                    'severity=INFO message="Check in" client=10.0.0.1 dst=192.0.2.12 '
                    'url=https://example.test/check method=POST ua=test bytes_out=123')
    analysis = run_structured_log_pipeline(parse_structured_log_text("\n".join(rows)))
    assert [f["label"] for f in analysis["findings"] if f["rule"] == "R21"] == [label]


def test_truncation_at_token_boundary():
    cut = ('[2026-12-01T13:48:08+00:00] event_id=EVT-00791 source=Proxy type=URL_ALLOW '
           'severity=INFO message="Web request allowed" client=10.20.')
    valid = cut + "1.2"
    assert not parse_structured_log_text(valid)["quality_findings"]
    full = [valid.replace("00791", f"{i:05}") + " url=https://example.test" for i in range(19)]
    quality = parse_structured_log_text("\n".join(full + [cut]))["quality_findings"]
    assert len(quality) == 1 and quality[0]["kind"] == "TRUNCATED_RECORD"
    assert "invalid client" in quality[0]["description"]
    assert "missing expected key(s): url" in quality[0]["description"]


def test_admin_rename():
    text = DATASET_PATH.read_text(encoding="utf8")
    def signatures(raw):
        analysis = run_structured_log_pipeline(parse_structured_log_text(raw))
        return [(f["rule"], f["label"], f["event_ids"]) for f in analysis["findings"]]
    assert signatures(text) == signatures(text.replace("admin.ops", "sysadmin.jane"))

def test_readiness_cap():
    from app.models.entities import ReadinessAssessment

    assessment = ReadinessAssessment(
        readiness_score=76, readiness_level="SIGNIFICANT_EVIDENCE_GAPS",
        factors_json={"uncapped_level_index": 1, "evidence_files_count": 1, "high_severity_open_gaps": 2})
    assert assessment.capped_by == "2 HIGH gaps"
    assert assessment.uncapped_level == "REVIEW_RECOMMENDED"


def test_collision_and_background_precision():
    from tools.evaluate_synthetic import evaluate_results

    gt = {"labeled_events": [{"label": "MAL", "stage": "test", "event_id": "EVT-00001"}]}
    finding = {"label": "malicious", "event_ids": ["EVT-00001@REC-1", "EVT-00002"]}
    ok, metrics = evaluate_results(gt, {"findings": [finding]})
    assert not ok and metrics["precision"] == .5 and metrics["event_recall"] == 1
    assert metrics["bg_false_positives"] == ["EVT-00002"]
