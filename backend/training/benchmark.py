"""Benchmark unchanged hard fixture and a benign subset without passing labels to analysis."""
import json
import statistics
import time
import tracemalloc
from tests.test_synthetic_hard import (
    _load_fixture, parse_structured_log_text, run_structured_log_pipeline, evaluate_results,
)


def measure(text, repetitions=3):
    samples = []
    for _ in range(repetitions):
        tracemalloc.start()
        start = time.perf_counter()
        parsed = parse_structured_log_text(text)
        result = run_structured_log_pipeline(parsed)
        samples.append((time.perf_counter()-start, tracemalloc.get_traced_memory()[1]))
        tracemalloc.stop()
    refs = {(e["event_id"], e["source"], e["type"], e["line_no"]) for e in parsed["events"]}
    findings = result["findings"] + result["correlations"]
    valid = sum(bool(f["event_refs"]) and all(
        (r["event_id"], r["source"], r["type"], r["line_no"]) in refs for r in f["event_refs"])
                for f in findings)
    return result, dict(seconds=statistics.median(s[0] for s in samples),
                        peak_python_bytes=statistics.median(s[1] for s in samples),
                        cited=valid, total=len(findings), hypotheses=len(result["hypotheses"]))


if __name__ == "__main__":
    raw, truth = _load_fixture()
    text = raw.decode("utf-8-sig")
    result, metrics = measure(text)
    _, report = evaluate_results(truth, result)
    metrics.update(stages=report["stages_found"], false_decoys=len(report["decoys_wrongly_malicious"]))
    decoys = {e["event_id"] for e in truth["labeled_events"] if e["label"] == "DECOY"}
    subset = [e["raw_line"] for e in parse_structured_log_text(text)["events"] if e["event_id"] in decoys]
    benign, control = measure("\n".join(subset), 1)
    control.update(records=len(subset), malicious_hits=sum(f["label"] == "malicious" for f in benign["findings"]))
    print(json.dumps(dict(full=metrics, decoy_subset=control), indent=2))
