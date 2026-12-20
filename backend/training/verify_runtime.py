"""Replay locked candidate scores through the actual runtime, including fallback routing."""
import json
import numpy as np
from training.selective import ROOT, TASKS, CASES, FRESH, scores, ai, st
from training.query_holdout import QUERIES, FINAL
from training.gates import eligible
from app.model_check import main as smoke


def replay():
    smoke()
    reference = json.loads((ROOT/"selective-report.json").read_text())
    for task, idx in [("event", 1), ("workflow", 3), ("intent", 7)]:
        domain, examples = TASKS[task]
        records = list(map(json.loads, (ROOT/(task+".jsonl")).read_text().splitlines()))
        reports = reference[task]["report"]
        for split, result in reports.items():
            if split in ("challenge", "fresh"):
                pairs = [(r[idx+1], r[idx]) for r in (CASES if split == "challenge" else FRESH)]
            elif split in ("queries", "final"):
                pairs = [(t, k) for k, texts in (QUERIES if split == "queries" else FINAL).items() for t in texts]
            else:
                pairs = [(r["input"], r["label"]) for r in records if r["split"] == split]
            texts, y = zip(*pairs)
            rows = ai.classify_domain_texts(domain, examples, list(texts))
            if not all(r[3] == st.VERSION for r in rows):
                raise RuntimeError("unexpected backend")
            pred = np.asarray([r[0] for r in rows])
            current = scores(np.asarray(y), pred, list(examples))
            assert np.allclose(current, result["candidate"]), (task, split, current, result["candidate"])
            assert np.flatnonzero(pred != y).tolist() == result["errors"]
            result["candidate"] = current
        assert eligible(reports, task)
        print(task, "runtime matches", flush=True)


if __name__ == "__main__":
    replay()
