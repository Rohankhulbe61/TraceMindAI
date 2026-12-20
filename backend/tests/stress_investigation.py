"""Opt-in local API stress test. Run in a fresh process for each size."""
from datetime import datetime, timedelta, timezone
import json
import os
import time

from tests.test_synthetic_hard import _load_fixture


def test_large_investigation(client):
    import psutil
    n = int(os.environ.get("TM_EXTRA_EVENTS", "10000"))
    case = "STRESS-101"
    assert client.post("/api/investigations", json={"id": case, "title": "Local load test"}).status_code == 201
    raw, _ = _load_fixture()
    start = datetime(2026, 12, 12, tzinfo=timezone.utc)
    noise = "\n".join(
        f'[{(start + timedelta(seconds=i)).isoformat()}] event_id=EVT-{10000+i:05d} '
        f'source=Windows-Security type=AUTH_SUCCESS severity=INFO message="Service logon" '
        f'user=svc-{i%80} src_ip=127.0.0.1 host=NODE-{i%160} method=Service logon_type=5'
        for i in range(n))
    body, footer = raw.rsplit(b"END OF SYNTHETIC DATASET", 1)
    content = body.rstrip()+b"\n"+noise.encode()+b"\nEND OF SYNTHETIC DATASET"+footer
    files = [("files", ("load.txt", content, "text/plain"))]
    mixed = os.environ.get("TM_MIXED") == "1"
    if mixed:
        files.extend([
            ("files", ("statement.txt", b"I did not approve TXN-893501 on ACC-66003.", "text/plain")),
            ("files", ("report.csv", b"transaction_id,account_id,status\nTXN-893501,ACC-66003,approved\n", "text/csv")),
        ])
    t = time.perf_counter()
    response = client.post("/api/evidence/upload", data={"investigation_id": case},
                           files=files)
    assert response.status_code == 201, response.text[:500]
    u = time.perf_counter()
    response = client.post(f"/api/analysis/{case}/run")
    assert response.status_code == 200, response.text[:500]
    a = time.perf_counter()
    if mixed:
        assert response.json()["records_analyzed"] >= n+2167
    result = client.get(f"/api/reports/{case}/results.json").json()
    peak = getattr(psutil.Process().memory_info(), "peak_wset", None)
    flagged = {eid for f in result["findings"] if f["label"] == "malicious" for eid in f["event_ids"]}
    unexpected = sum(f"EVT-{10000+i:05d}" in flagged for i in range(n))
    print(json.dumps(dict(extra=n, mixed=mixed, records=result["distinct_event_count"], upload=u-t, analysis=a-u,
                          peak_bytes=peak, flagged_background=unexpected, findings=len(result["findings"]))))
    assert result["distinct_event_count"] == 2183+n
    assert not unexpected
