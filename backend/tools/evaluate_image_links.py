"""Evaluate OCR and exact identifier links against a locally labelled JSON manifest."""
import argparse
import json
from pathlib import Path
import time
import tracemalloc

from app.services.historical_links import identifiers
from app.services.image_ocr import TesseractProvider, _pages, validate_image


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("manifest", type=Path)
    args = parser.parse_args()
    manifest = json.loads(args.manifest.read_text(encoding="utf-8"))
    provider = TesseractProvider()
    extracted, exact, total, timings = {}, 0, 0, []
    tracemalloc.start()
    for item in manifest["images"]:
        path = args.manifest.parent / item["path"]
        data = path.read_bytes()
        fmt = "PNG" if path.suffix.lower() == ".png" else "JPEG"
        validate_image(data, fmt)
        start = time.perf_counter()
        text = []
        for _, png, *_ in _pages(data, fmt):
            rows, _ = provider.extract(png)
            text.extend(row["text"] for row in rows)
        timings.append(time.perf_counter() - start)
        values = {(kind, norm) for kind, _, norm in identifiers("\n".join(text))}
        extracted[item["id"]] = values
        expected = {tuple(v) for v in item["critical_fields"]}
        exact += len(expected & values)
        total += len(expected)
    truth = {tuple(sorted(pair)) for pair in manifest.get("true_links", [])}
    predicted = set()
    ids = list(extracted)
    for i, a in enumerate(ids):
        for b in ids[i+1:]:
            if extracted[a] & extracted[b]:
                predicted.add(tuple(sorted((a, b))))
    _, peak = tracemalloc.get_traced_memory()
    print(json.dumps({"critical_field_exact_match": exact / total if total else None,
                      "false_historical_links": len(predicted - truth),
                      "missed_historical_links": len(truth - predicted),
                      "latency_seconds": timings, "python_peak_bytes": peak,
                      "memory_note": "Python allocations only; measure worker and Tesseract RSS externally."}, indent=2))


if __name__ == "__main__":
    main()
