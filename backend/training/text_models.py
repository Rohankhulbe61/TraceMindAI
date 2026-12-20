"""Compare frozen runtime and candidate on identical held-out inputs."""
import hashlib
import json
import os
os.environ["HF_HUB_OFFLINE"] = "1"
import numpy as np
import sklearn
from sklearn.metrics import f1_score, log_loss, classification_report, confusion_matrix
from app.services import ai_models as ai, text_features as tf
from training.generate import ROOT
from training.challenge import CASES

TASKS = {
    "event": ("chronotrace_category", ai.CHRONOTRACE_EXEMPLARS),
    "workflow": ("workflow_stage", ai.WORKFLOW_STAGE_EXEMPLARS),
    "stance": ("authorization_stance", ai.AUTHORIZATION_STANCE_EXEMPLARS),
    "intent": ("nl_search_intent", ai.NL_INTENT_EXEMPLARS),
}


def matrix(texts, task):
    vec, backend = ai.encode_texts_batch(texts)
    if backend != tf.MODEL:
        raise RuntimeError(backend)
    return tf.features(texts, vec, task == "stance")


def evaluate(task, index, manifest):
    domain, examples = TASKS[task]
    raw = (ROOT/(task+".jsonl")).read_bytes()
    if hashlib.sha256(raw).hexdigest() != manifest["tasks"][task]["sha256"]:
        raise ValueError("dataset changed")
    rows = list(map(json.loads, raw.splitlines()))

    def batch(split):
        if split == "challenge":
            return [r[index+1] for r in CASES], [r[index] for r in CASES]
        part = [r for r in rows if r["split"] == split]
        return [r["input"] for r in part], [r["label"] for r in part]

    texts, y = batch("train")
    for label, phrases in examples.items():
        texts.extend(phrases)
        y.extend([label]*len(phrases))
    x = matrix(texts, task)
    valid, expected = batch("validation")
    v = matrix(valid, task)
    choices = []
    for c in (0.3, 2, 10):
        clf = ai._make_logreg(c, 500).set_params(class_weight="balanced").fit(x, y)
        score = f1_score(expected, clf.predict(v), average="macro")
        choices.append((score, c, clf))
    score, c, clf = max(choices, key=lambda row: row[0])
    labels = clf.classes_
    model = dict(weights=clf.coef_.round(8).tolist(), bias=clf.intercept_.tolist(),
                 labels=labels.tolist(), temperature=1., C=c)
    model["temperature"] = min([.5, .75, 1., 1.5, 2.], key=lambda t: log_loss(
        expected, tf.probabilities(v, dict(model, temperature=t)), labels=labels))
    report = {}
    for split in ("validation", "test", "challenge"):
        texts, truth = batch(split)
        old = [r[0] for r in ai.classify_domain_texts(domain, examples, texts, legacy_only=True)]
        probs = tf.probabilities(v if split == "validation" else matrix(texts, task), model)
        pred = labels[probs.argmax(axis=1)]
        known = [i for i, actual in enumerate(truth) if actual in examples]
        def known_f1(values):
            return f1_score([truth[i] for i in known], [values[i] for i in known],
                            labels=list(examples), zero_division=0, average="macro")
        report[split] = dict(legacy=f1_score(truth, old, average="macro"),
                             candidate=f1_score(truth, pred, average="macro"),
                             legacy_known=known_f1(old), candidate_known=known_f1(pred),
                             loss=log_loss(truth, probs, labels=labels),
                             matrix=confusion_matrix(truth, pred, labels=labels).tolist(),
                             metrics=classification_report(truth, pred, zero_division=0, output_dict=True))
        print(task, split, {k: round(val, 3) for k, val in report[split].items() if isinstance(val, float)}, flush=True)
    return domain, model, report


if __name__ == "__main__":
    manifest = json.loads((ROOT/"manifest.json").read_text())
    models, reports = {}, {}
    for n, task in enumerate(TASKS):
        domain, model, report = evaluate(task, 2*n+1, manifest)
        reports[task] = report
        if (all(r["candidate"] > r["legacy"] and r["candidate_known"] >= r["legacy_known"]
                for r in report.values()) and report["test"]["candidate"] >= .85):
            models[domain] = model
    data = dict(schema=tf.VERSION, backend=tf.MODEL, domains=models, sklearn=sklearn.__version__,
                manifest=hashlib.sha256((ROOT/"manifest.json").read_bytes()).hexdigest())
    raw = json.dumps(data, sort_keys=True, separators=(",", ":")).encode()
    (ROOT/"language-v2.json").write_bytes(raw)
    (ROOT/"language-v2.sha256").write_bytes(hashlib.sha256(raw).hexdigest().encode())
    (ROOT/"language-report.json").write_text(json.dumps(reports, indent=2))
    print("Eligible:", list(models))
