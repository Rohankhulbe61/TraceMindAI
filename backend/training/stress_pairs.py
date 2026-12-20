"""Stress the document correlation engine using source-blocked, shuffled batches."""
import json
import random
import time
import psutil
from app.models.entities import EvidenceRecord
from app.services.correlation_service import discover_cross_source_correlations


def run(n=5000):
    records = []
    expected = set()
    rng = random.Random(284)
    for source in ("mail", "ledger"):
        order = list(range(n))
        rng.shuffle(order)
        for i in order:
            # Every fifth ledger entry refers to an unrelated payment.
            ref = i + (n if source == "ledger" and i % 5 == 0 else 0)
            transaction = f"TXN-{100000+ref}"
            if source == "ledger" and ref == i:
                expected.add((f"mail-{i}", f"ledger-{i}"))
            records.append(EvidenceRecord(
                id=f"{source}-{i}", evidence_id=source, source_filename=source,
                content="Please process the monthly remittance" if source == "mail" else "Recurring payment posted",
                structured_json={"transaction_id": transaction, "device_id": f"terminal-{i%100}"},
                entities_json=[{"entity_type": "TRANSACTION_ID", "normalized_value": transaction,
                                "value": transaction}]))
    start = time.perf_counter()
    pairs, backend = discover_cross_source_correlations(records)
    elapsed = time.perf_counter()-start
    actual = {(p["record_a"].id, p["record_b"].id) for p in pairs}
    print(json.dumps(dict(records=len(records), expected=len(expected), found=len(actual),
                          missed=len(expected-actual), extra=len(actual-expected), seconds=elapsed,
                          peak_bytes=getattr(psutil.Process().memory_info(), "peak_wset", None),
                          backend=backend)))
    assert actual == expected


if __name__ == "__main__":
    run()
