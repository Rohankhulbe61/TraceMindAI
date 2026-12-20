import hashlib

from app.services import text_features as tf
from app.services import ai_models as ai


def test_language_inference_and_cache(monkeypatch):
    import numpy as np
    monkeypatch.setattr(ai, "get_embedding_model", lambda: (object(), tf.MODEL))
    monkeypatch.setattr(ai, "encode_texts_batch", lambda texts: (np.zeros((len(texts), 384)), tf.MODEL))
    texts = ["I authorized this", "I didn't authorize this", "Who authorized this?"]
    predictions = ai.classify_domain_texts("authorization_stance", ai.AUTHORIZATION_STANCE_EXEMPLARS, texts)
    assert all(r[3] == tf.VERSION for r in predictions)
    assert predictions[1][2]["DENIAL_DISPUTE"] > predictions[0][2]["DENIAL_DISPUTE"]
    assert predictions[2][2]["NEUTRAL"] > predictions[0][2]["NEUTRAL"]


def test_invalid_language_model(monkeypatch, tmp_path):
    path = tmp_path/"language.json"
    monkeypatch.setattr(tf, "PATH", path)
    try:
        for raw in (b"{}", b"not-json", b'{"schema":"bad"}'):
            tf.load.cache_clear()
            path.write_bytes(raw)
            path.with_suffix(".sha256").write_text(hashlib.sha256(raw).hexdigest())
            assert not tf.load()
    finally:
        tf.load.cache_clear()


def test_template_split_isolation():
    from training.language import BANKS
    for labels in BANKS.values():
        banks = [set() for _ in range(3)]
        for phrases in labels.values():
            for bank, text in zip(banks, phrases.split(";"), strict=True):
                bank.update(text.split("|"))
        assert not banks[0] & banks[1]
        assert not (banks[0] | banks[1]) & banks[2]



def test_inquiry_is_not_authorization():
    from app.services.consistency_service import _determine_auth_polarity
    for text in ["Who approved the wire?", "Approval status unknown", "Was this unauthorized?",
                 "Consent remains under consideration", "Awaiting manager approval",
                 "Review: has the wire been authorized? (ticket 9)"]:
        assert _determine_auth_polarity(text, "DENIAL_DISPUTE", {"DENIAL_DISPUTE": .9}, {})[0] == "NEUTRAL"
    assert not tf.unresolved_authorization("I never approved this. Who did?")


def test_disjoint_transfers_and_unresolved_claims(client):
    case = "LANG-207"
    assert client.post("/api/investigations", json={"id": case, "title": "Independent reimbursement review"}).status_code == 201

    def upload(name, text):
        response = client.post("/api/evidence/upload", data={"investigation_id": case},
                               files=[("files", (name, text.encode(), "text/plain"))])
        assert response.status_code == 201

    def conflicts():
        result = client.post(f"/api/analysis/{case}/run")
        assert result.status_code == 200, result.text
        return client.get(f"/api/consistency/{case}").json()["by_type"].get("CONFLICTING_STATEMENTS", 0)

    upload("memo.txt", "I authorized the reimbursement TXN-91821 on ACC-81922.")
    upload("response.txt", "I never authorized the reimbursement TXN-91827 on ACC-81922.")
    upload("question.txt", "Who approved the reimbursement TXN-91827 on ACC-81922?")
    assert not conflicts()
    upload("correction.txt", "I never authorized the reimbursement TXN-91821 on ACC-81922.")
    assert conflicts()
