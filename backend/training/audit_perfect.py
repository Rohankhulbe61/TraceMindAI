"""Reproduce both v2 perfect scores and compare unique clauses and fresh prose."""
import json
import numpy as np
from sklearn.metrics import f1_score, confusion_matrix
from training.text_models import evaluate, matrix, ROOT, tf
from training.unseen import CASES
from training.language import BANKS


def score(model, task, pairs):
    texts, y = zip(*pairs)
    labels = np.asarray(model["labels"])
    predictions = labels[tf.probabilities(matrix(list(texts), task), model).argmax(axis=1)]
    return dict(n=len(texts), macro_f1=f1_score(y, predictions, average="macro"),
                matrix=confusion_matrix(y, predictions, labels=labels).tolist(),
                errors=[i for i, (p, truth) in enumerate(zip(predictions, y)) if p != truth])


if __name__ == "__main__":
    manifest = json.loads((ROOT/"manifest.json").read_text())
    results = {}
    for task, idx in (("event", 1), ("stance", 5)):
        _, model, report = evaluate(task, idx, manifest)
        units = [[(text, label) for label, bank in BANKS[task].items()
                  for text in bank.split(";")[i].split("|")] for i in range(3)]
        rows = [r for r in map(json.loads, (ROOT/(task+".jsonl")).read_text().splitlines())
                if r["split"] == "test"]
        result = dict(test=report["test"]["candidate"], rows=len(rows),
                      unique_inputs=len({r["input"] for r in rows}),
                      overlap=sorted(set(t for t, _ in units[0]) & set(t for t, _ in units[2])),
                      labels=model["labels"], clauses=score(model, task, units[2]),
                      fresh=score(model, task, [(r[idx+1], r[idx]) for r in CASES]))
        results[task] = result
        print(task, result, flush=True)
    (ROOT/"perfect-audit.json").write_text(json.dumps(results, indent=2))
