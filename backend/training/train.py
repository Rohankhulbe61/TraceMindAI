"""Offline comparison only. Never writes to the application artifact directory."""
from difflib import SequenceMatcher
import hashlib
import json
import time
import numpy as np
from sklearn.ensemble import HistGradientBoostingClassifier, IsolationForest
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import (classification_report, confusion_matrix, f1_score,
                             average_precision_score, brier_score_loss)
from sklearn.pipeline import make_pipeline
from training.generate import ROOT, TEXT


def features(x):
    if "left" not in x:
        return [v for k, v in sorted(x.items()) if k not in ("user", "host")]
    a, b = x["left"], x["right"]
    base = [SequenceMatcher(None, a, b).ratio(), a == b, a[0] == b[0],
            a.split("@")[-1] == b.split("@")[-1]]
    if "a" not in x:
        return base + [x["shared_ip"]]
    return base + [x["a"] == x["b"], x["b"] is not None and x["a"] != x["b"],
                   x["session"], x["independent"], abs(x["skew"]), x["delay"],
                   SequenceMatcher(None, x["text"], x["response"]).ratio()]


def evaluate(task, meta):
    start = time.perf_counter()
    path = ROOT / (task+".jsonl")
    with path.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != meta["sha256"]:
            raise ValueError("Data changed")
    groups = {k: [] for k in ("train", "validation", "test")}
    with path.open() as stream:
        for line in stream:
            row = json.loads(line)
            groups[row["split"]].append(row)

    def batch(name):
        rows = groups[name]
        return ([r["input"] if task in TEXT else features(r["input"]) for r in rows],
                np.array([r["label"] for r in rows]))

    x, y = batch("train")
    v, truth = batch("validation")
    models = {"logistic": LogisticRegression(max_iter=1000),
              "hist": HistGradientBoostingClassifier(random_state=73)}
    if task in TEXT:
        models = {name: make_pipeline(TfidfVectorizer(analyzer=name, ngram_range=span),
                                      LogisticRegression(max_iter=500))
                  for name, span in [("word", (1, 2)), ("char", (3, 5))]}
    if task == "anomaly":
        models["isolation"] = IsolationForest(random_state=73, contamination="auto")
    validation = {}
    thresholds = {}
    for name, model in models.items():
        model.fit(x, y)
        if name == "isolation":
            pred = (model.predict(v) == -1).astype(int)
        elif len(model.classes_) == 2:
            scores = model.predict_proba(v)[:, 1]
            threshold = max(np.arange(.1, .95, .05), key=lambda t: f1_score(truth, scores >= t))
            thresholds[name] = threshold
            pred = (scores >= threshold).astype(int)
        else:
            pred = model.predict(v)
        validation[name] = f1_score(truth, pred, average="macro")
    name = max(validation, key=validation.get)
    model = models[name]
    test, labels = batch("test")
    if name == "isolation":
        predicted = (model.predict(test) == -1).astype(int)
    elif name in thresholds:
        scores = model.predict_proba(test)[:, 1]
        predicted = (scores >= thresholds[name]).astype(int)
    else:
        predicted = model.predict(test)
    report = dict(selected=name, validation=validation, thresholds=thresholds,
                  metrics=classification_report(labels, predicted, output_dict=True, zero_division=0),
                  matrix=confusion_matrix(labels, predicted).tolist(), classes=np.unique(y).tolist(),
                  seconds=time.perf_counter()-start)
    if name in thresholds:
        report.update(average_precision=average_precision_score(labels, scores),
                      brier=brier_score_loss(labels, scores),
                      fp_per_1000=1000*np.mean(predicted[labels == 0]))
    for family in sorted({r["family"] for r in groups["test"]}):
        mask = [r["family"] == family for r in groups["test"]]
        report.setdefault("family_macro_f1", {})[family] = f1_score(labels[mask], predicted[mask], average="macro")
    print(task, name, report["metrics"]["macro avg"]["f1-score"])
    return report


if __name__ == "__main__":
    manifest = json.loads((ROOT/"manifest.json").read_text())
    results = {k: evaluate(k, v) for k, v in manifest["tasks"].items() if v["count"]}
    (ROOT/"metrics.json").write_text(json.dumps(results, indent=2))
