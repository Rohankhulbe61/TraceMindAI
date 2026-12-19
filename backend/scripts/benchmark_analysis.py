"""Run from a fresh process with a synthetic TXT input. Requires both full ML engines."""
import argparse
import hashlib
import re
from collections import Counter
import json
import logging
import os
from pathlib import Path
import sys
import tempfile
from time import perf_counter


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("synthetic_txt", type=Path)
    args = parser.parse_args()
    data = args.synthetic_txt.read_bytes()
    backend = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(backend))
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        os.environ.update(
            TRACEMIND_DB_URL=f"sqlite:///{(root / 'benchmark.db').as_posix()}",
            TRACEMIND_UPLOAD_DIR=str(root / "uploads"),
            TRACEMIND_OBJECT_STORAGE_PROVIDER="local", TRACEMIND_PERFORMANCE_METRICS="true",
            HF_HUB_OFFLINE="1", OMP_NUM_THREADS="2", MKL_NUM_THREADS="2",
        )
        logging.basicConfig(level=logging.WARNING)
        logging.getLogger("tracemind.performance").setLevel(logging.INFO)
        from fastapi.testclient import TestClient
        from app.main import app
        from app.database import engine, SessionLocal, ensure_runtime_initialized
        from app.models.entities import EvidenceFile, EvidenceRecord, EvidenceGap, ECVEFinding

        ensure_runtime_initialized(engine)
        try:
            # Initialization above is sufficient. Skip the demo-file-writing startup hook.
            client = TestClient(app)
            try:
                client.post("/api/investigations", json={"id": "BENCH", "title": "Synthetic benchmark"}).raise_for_status()
                client.post("/api/evidence/upload", data={"investigation_id": "BENCH"},
                            files={"files": ("events.txt", data, "text/plain")}).raise_for_status()
                for run in ("cold", "warm"):
                    start = perf_counter()
                    response = client.post("/api/analysis/BENCH/run")
                    elapsed = perf_counter() - start
                    response.raise_for_status()
                    summary = response.json()
                    assert summary["embedding_backend"].startswith("sentence-transformers:")
                    assert summary["nlp_backend"].startswith("spacy:en_core_web_sm")
                    with SessionLocal() as db:
                        file = db.query(EvidenceFile).one()
                        assert file.sha256_hash.lower() == hashlib.sha256(data).hexdigest()
                        records = db.query(EvidenceRecord).order_by(EvidenceRecord.record_index).all()
                        source_ids = re.findall(rb"\bevent_id=(\S+)", data)
                        parsed_ids = [r.structured_json.get("log_event_id") for r in records
                                      if r.structured_json.get("log_event_id")]
                        summary["explicit_event_ids"] = len(parsed_ids)
                        if parsed_ids:
                            assert [i.decode() for i in source_ids] == parsed_ids
                            assert all(r.timestamp_normalized is not None for r in records
                                       if r.structured_json.get("log_event_id"))
                        for model, attr in ((EvidenceGap, "gap_category"), (ECVEFinding, "ecve_level")):
                            summary[attr] = Counter(value for value, in db.query(getattr(model, attr)))
                    print(json.dumps({"run": run, "seconds": elapsed, **summary}), flush=True)
            finally:
                client.close()
        finally:
            engine.dispose()


if __name__ == "__main__":
    main()
