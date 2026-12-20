"""Compare the original weighted score on synthetic pairs with cached CPU embeddings."""
import json
import math
import os

os.environ["HF_HUB_OFFLINE"] = "1"

from sklearn.metrics import classification_report
from app.services.correlation_service import compute_hybrid_score
from app.services.embedding_service import encode_texts_batch
from training.generate import ROOT


def compare():
    with (ROOT/"correlation.jsonl").open() as stream:
        rows = [row for row in map(json.loads, stream) if row["split"] == "test"]
    pairs = [row["input"] for row in rows]
    phrases = sorted({p[k] for p in pairs for k in ("text", "response")})
    embeddings, backend = encode_texts_batch(phrases)
    vectors = dict(zip(phrases, embeddings))
    predictions = []
    for p in pairs:
        a, b = vectors[p["text"]], vectors[p["response"]]
        if isinstance(a, dict):
            similarity = sum(v*b.get(k, 0) for k, v in a.items())
        else:
            import numpy as np
            similarity = float(np.dot(a, b)/(np.linalg.norm(a)*np.linalg.norm(b) or 1))
        entity = float(p["left"] == p["right"] or p["a"] == p["b"])
        proximity = math.exp(-abs(p["delay"]+p["skew"]/60)/360)
        score, _ = compute_hybrid_score(max(similarity, 0), entity, proximity, .45, .35, .20)
        predictions.append(int(score >= .38 or similarity >= .48 or entity >= .5))
    metrics = classification_report([r["label"] for r in rows], predictions, output_dict=True, zero_division=0)
    print(backend, metrics["1"])
    (ROOT/"weighted.json").write_text(json.dumps(dict(backend=backend, metrics=metrics), indent=2))


if __name__ == "__main__":
    compare()
