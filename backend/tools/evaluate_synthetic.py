"""Evaluation harness comparing TraceMind structured-log results.json to ground_truth.json (WI-15)."""

import collections
import json
from pathlib import Path
import sys
from typing import Any, Dict, Tuple


def evaluate_results(gt: Dict[str, Any], res: Dict[str, Any]) -> Tuple[bool, Dict[str, Any]]:
    labeled = gt["labeled_events"]
    mal = [e for e in labeled if e["label"] == "MAL"]
    dec = [e for e in labeled if e["label"] == "DECOY"]

    flagged_mal = set()
    explained = set()
    for f in res.get("findings", []):
        ids = {eid.split("@", 1)[0] for eid in f.get("event_ids") or []}
        if f.get("label") == "malicious":
            flagged_mal |= ids
        if f.get("label") == "explained":
            explained |= ids

    by_stage = collections.defaultdict(list)
    for e in mal:
        by_stage[e["stage"]].append(e["event_id"])
    stage_found = {
        s: (len(set(ids) & flagged_mal) / len(ids))
        for s, ids in by_stage.items()
    }
    stages_ok = [s for s, r in stage_found.items() if r >= 0.5]
    recall = len(stages_ok) / len(by_stage) if by_stage else 0.0

    bad_decoys = [e["event_id"] for e in dec if e["event_id"] in flagged_mal]
    dec_explained = [e["event_id"] for e in dec if e["event_id"] in explained]

    expected_q = {a[0]: a[1] for a in gt.get("anomalies", [])}
    got_q = {q["event_id"]: q["kind"] for q in res.get("quality_findings", [])}
    missing_q = sorted(i for i in expected_q if i not in got_q)
    extra_q = sorted(i for i in got_q if i not in expected_q)

    # Explainability coverage: % of findings with >=1 cited event_id and >=1 counter-explanation
    all_findings = res.get("findings", [])
    expl_ok = sum(
        1 for f in all_findings
        if (f.get("event_ids") and f.get("benign_alternatives"))
    )
    expl_cov = (expl_ok / len(all_findings)) if all_findings else 1.0

    truth = {e["event_id"] for e in mal}
    hits = len(flagged_mal & truth)
    precision = hits / max(1, len(flagged_mal))
    event_recall = hits / max(1, len(truth))
    report = {
        "precision": precision,
        "event_recall": event_recall,
        "bg_false_positives": sorted(flagged_mal - truth),
        "stage_recall": round(recall, 4),
        "stages_found": len(stages_ok),
        "stages_total": len(by_stage),
        "missed_stages": sorted(set(by_stage) - set(stages_ok)),
        "per_stage_coverage": {s: round(stage_found[s], 4) for s in sorted(stage_found)},
        "decoys_wrongly_malicious": bad_decoys,
        "decoys_explained": len(dec_explained),
        "decoys_total": len(dec),
        "quality_missing": missing_q,
        "quality_extra": extra_q,
        "explainability_coverage": round(expl_cov, 4),
    }
    ok = precision >= .99 and event_recall >= .995 and (recall >= 0.90) and (not bad_decoys) and (not missing_q) and (not extra_q)
    return ok, report


def main() -> int:
    if len(sys.argv) < 3:
        print("Usage: python evaluate_synthetic.py <ground_truth.json> <results.json>")
        return 2
    gt = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    res = json.loads(Path(sys.argv[2]).read_text(encoding="utf-8"))
    ok, report = evaluate_results(gt, res)
    print(f"seed={gt.get('seed')} precision={report['precision']:.4f} event recall={report['event_recall']:.4f}")
    print(f"stage recall: {report['stage_recall']:.2f}  ({report['stages_found']}/{report['stages_total']})")
    print("missed stages:", report["missed_stages"])
    print("decoys wrongly malicious:", report["decoys_wrongly_malicious"])
    print(f"decoys explained: {report['decoys_explained']} / {report['decoys_total']}")
    print("quality missing:", report["quality_missing"], " extra:", report["quality_extra"])
    print(f"explainability coverage: {report['explainability_coverage']:.2%}")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
