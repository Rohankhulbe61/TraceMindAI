"""Validation-only selection. Historical gates plus an independent challenge."""
import hashlib
import json
import os
os.environ["HF_HUB_OFFLINE"] = "1"
import numpy as np
from training.gates import eligible
from sklearn.metrics import f1_score, log_loss, confusion_matrix
from training.text_models import TASKS, ROOT, matrix, ai, tf
from training.language import BANKS
from training.challenge import CASES
from training.unseen import CASES as FRESH
from app.services import selective_text as st

# Use semantic units, never sample-count weighting via randomized IDs.
OTHER = {
    "event": ["n/a", "file enclosed", "revision three", "see next page", "for reference only",
              "end of document", "none provided", "to follow", "miscellaneous", "undetermined"],
    "workflow": ["routine maintenance", "meeting notes", "not specified", "see enclosure",
                 "draft copy", "undetermined", "no status supplied", "not recorded", "no stage indicated"],
    "intent": ["please repeat", "keep going", "hello", "thank you", "what else", "clarify",
               "never mind", "I'm lost", "start again", "more information please"],
}


def scores(y, pred, known):
    mask = np.isin(y, known)
    return [f1_score(y, pred, average="macro"),
            f1_score(y[mask], pred[mask], labels=known, average="macro", zero_division=0)]


def run(task, idx, provenance):
    domain, examples = TASKS[task]
    known = list(examples)
    labels = np.array(known + [st.UNKNOWN[domain]])
    raw = (ROOT/(task+".jsonl")).read_bytes()
    assert hashlib.sha256(raw).hexdigest() == provenance["tasks"][task]["sha256"]
    rows = list(map(json.loads, raw.splitlines()))
    units = {k: s.split(";")[0].split("|") + examples.get(k, []) for k, s in BANKS[task].items()}
    units[labels[-1]].extend(OTHER[task])
    train = [(t, k) for k, texts in units.items() for t in dict.fromkeys(texts)]
    training, target = zip(*train)
    x = matrix(list(training), task)
    clf = ai._make_logreg(5).set_params(class_weight="balanced").fit(x, target)
    model = dict(labels=clf.classes_.tolist(), weights=clf.coef_.round(8).tolist(),
                 bias=clf.intercept_.round(8).tolist(), temperature=1.)
    if task == "intent":
        # An unknown prediction also needs support from the nearest semantic
        # example. Use the training set only, stored as normalized vectors.
        model["support"] = x.round(7).tolist()
        model["unsupported"] = [k == labels[-1] for k in target]
    reports = {}
    splits = ["validation", "test", "challenge", "fresh"]
    if task == "intent":
        splits.extend(["queries", "final"])
    for split in splits:
        if split in ("queries", "final"):
            from training.query_holdout import QUERIES, FINAL
            if split == "final":
                QUERIES = FINAL
            text = [q for questions in QUERIES.values() for q in questions]
            y = np.array([k for k, questions in QUERIES.items() for _ in questions])
        elif split in ("challenge", "fresh"):
            cases = CASES if split == "challenge" else FRESH
            text = [r[idx+1] for r in cases]
            y = np.array([r[idx] for r in cases])
        else:
            batch = [r for r in rows if r["split"] == split]
            text = [r["input"] for r in batch]
            y = np.array([r["label"] for r in batch])
        assert not set(training).intersection(text)
        old = ai.classify_domain_texts(domain, examples, text, legacy_only=True)
        base = np.array([[record[2][k] for k in known] for record in old])
        legacy = scores(y, np.array([r[0] for r in old]), known)
        vec = matrix(text, task)
        if split == "validation":
            model["temperature"] = min([.25, .5, .75, 1.], key=lambda t: log_loss(
                y, tf.probabilities(vec, dict(model, temperature=t)), labels=clf.classes_))
            options = []
            for threshold in (.55, .65, .75, .85, .95):
                # Search decisions also determine downstream filters. Retain
                # legacy rankings for supported queries and learn abstention only.
                for switch in ((0.,) if task == "intent" else (0., .25, .35, .45)):
                    pred = labels[st.combine(domain, known, base, vec, dict(
                        model, switch=switch, abstain=threshold)).argmax(axis=1)]
                    f, k = scores(y, pred, known)
                    if k >= legacy[1]:
                        options.append((f, k, -switch, threshold))
            if not options:
                raise ValueError("No eligible validation setting")
            _, _, switch, threshold = max(options)
            model.update(switch=-switch, abstain=threshold)
        pred = labels[st.combine(domain, known, base, vec, model).argmax(axis=1)]
        result = scores(y, pred, known)
        reports[split] = dict(legacy=legacy, candidate=result, n=len(y),
                              matrix=confusion_matrix(y, pred, labels=labels).tolist(),
                              labels=labels.tolist(), errors=np.flatnonzero(y != pred).tolist())
        print(task, split, np.round(legacy, 4), np.round(result, 4), flush=True)
    return model, reports


if __name__ == "__main__":
    manifest = json.loads((ROOT/"manifest.json").read_text())
    models, results = {}, {}
    for task, idx in [("event", 1), ("workflow", 3), ("intent", 7)]:
        model, reports = run(task, idx, manifest)
        results[task] = dict(report=reports, passed=eligible(reports, task),
                             settings={k: model[k] for k in ("switch", "abstain", "temperature")})
        if eligible(reports, task):
            models[TASKS[task][0]] = model
    data = dict(schema=st.VERSION, backend=tf.MODEL, domains=models)
    raw = json.dumps(data, sort_keys=True, separators=(",", ":")).encode()
    (ROOT/"selective-v3.json").write_bytes(raw)
    (ROOT/"selective-v3.sha256").write_bytes(hashlib.sha256(raw).hexdigest().encode())
    (ROOT/"selective-report.json").write_text(json.dumps(results, indent=2))
    print("Eligible", list(models))
