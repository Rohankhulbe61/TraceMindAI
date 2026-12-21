import json
import subprocess
import sys
from pathlib import Path

import pytest

from tools.evaluate_synthetic import evaluate_results


@pytest.mark.slow
@pytest.mark.parametrize("seed", [1111, 2222, 3333, 4444, 5555])
def test_generated_investigation(client, tmp_path, seed):
    generator = Path(__file__).parent / "fixtures" / "gen.py"
    subprocess.run([sys.executable, str(generator), "--seed", str(seed),
                    "--out-dir", str(tmp_path)], check=True)
    dataset = next(tmp_path.glob("*.txt"))
    gt = json.loads(next(tmp_path.glob("*.json")).read_text())
    inv = f"TM-{seed}"
    assert client.post("/api/investigations", json={"id": inv, "title": inv}).status_code == 201
    assert client.post("/api/evidence/upload", data={"investigation_id": inv},
                       files={"files": (dataset.name, dataset.read_bytes(), "text/plain")}).status_code == 201
    assert client.post(f"/api/analysis/{inv}/run").status_code == 200
    results = client.get(f"/api/reports/{inv}/results.json").json()
    ok, report = evaluate_results(gt, results)
    print(f"{seed}: stages={report['stages_found']} precision={report['precision']:.4f} "
          f"recall={report['event_recall']:.4f} decoys={report['decoys_explained']}")
    assert ok and report["stage_recall"] == 1 and report["decoys_explained"] == 121
    assert report["precision"] >= .99 and report["event_recall"] >= .995
    assert len([q for q in results["quality_findings"] if q["kind"] != "QUALITY_SUSPECT"]) == 13
    primary = [h for h in results["hypotheses"] if h["hypothesis_type"] == "PRIMARY_INCIDENT_CHAIN"]
    assert len(primary) == 1 and primary[0]["confidence"] == "HIGH" and primary[0]["stage_count"] == 22
    assert "192.0.2.10" not in primary[0]["entities"]["iocs_ips"]
