import pytest
from app.services import selective_text as st
from training.gates import eligible


@pytest.mark.parametrize("split", ["validation", "test", "challenge", "fresh", "queries", "final"])
def test_gate_rejects_regression_on_any_slice(split):
    reports = {key: {"legacy": [.7, .9], "candidate": [.91, .9]}
               for key in ("validation", "test", "challenge", "fresh", "queries", "final")}
    assert eligible(reports, "intent")
    reports[split]["candidate"][1] = .899
    assert not eligible(reports, "intent")
    reports[split]["candidate"] = [.7, .91]
    assert not eligible(reports, "intent")
    reports[split]["candidate"] = [.91, .9]
    reports["test"]["candidate"][0] = .8499
    assert not eligible(reports, "intent")


def test_metadata_cannot_establish_consent():
    from app.services.consistency_service import _determine_auth_polarity
    assert _determine_auth_polarity("Consent has been provided.", "AFFIRMATIVE",
                                    {"AFFIRMATIVE": .97}, {})[0] == "AFFIRMATIVE"
    for text in ["Record length 4096", "Decision field left empty"]:
        assert _determine_auth_polarity(text, "AFFIRMATIVE", {"AFFIRMATIVE": .97}, {})[0] == "NEUTRAL"


def test_missing_selective_artifact(monkeypatch, tmp_path):
    monkeypatch.setattr(st, "PATH", tmp_path/"missing.json")
    st.load.cache_clear()
    try:
        assert st.load() == {}
    finally:
        st.load.cache_clear()
