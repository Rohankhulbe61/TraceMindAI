# OCR and historical linking

OCR is enabled in the Azure backend image and off by default in other runtimes.
Historical linking is off by default. Settings can be changed with environment
variables before restarting the API and OCR worker.

## Image OCR

Set `IMAGE_OCR_ENABLED=true`. Install `pip install -r requirements-ocr.txt`
and the system Tesseract executable and desired pretrained language packs.
Check `tesseract --list-langs`. Set `TRACEMIND_OCR_LANGUAGES=eng` or a
plus-separated installed language list. Optional settings include
`TRACEMIND_OCR_TIMEOUT_SECONDS` (1–120, default 30) and
`TRACEMIND_OCR_MAX_PIXELS` (default 16000000).

The Azure backend image includes Pillow, Tesseract and the English language
pack. It runs one OCR worker thread alongside the API with the same database
and object storage configuration. Local installations can run a supervised
worker from the backend directory:

```sh
python -m app.services.image_ocr worker
```

The API enqueues work in the database. The worker claims leased jobs, retries
transient failures up to three times and recovers expired leases. Missing
Tesseract or language packs produce UNAVAILABLE. Restore dependencies and
explicitly reset the affected job to PENDING only after checking its evidence
still exists. Run one worker per desired concurrency slot. Each Tesseract
process uses one OpenMP thread and a timeout. POSIX child processes also have
CPU and address-space limits. On Windows or containers apply OS-level memory
limits to the worker. OCR is unavailable on serverless deployments without a
separately supervised worker and durable storage.

JPEG and PNG originals are retained unchanged. OCR works on decoded copies.
PDF pages with no text and large image regions not overlapping embedded text
are eligible. Pages with overlapping text are conservatively skipped to avoid
duplicates. PDF coordinates use unrotated page points. Image coordinates use
stored pixel orientation. No EXIF timestamp is treated as event time.
OCR confidence is the mean Tesseract word score on its 0–100 scale and is not
a probability of truth. Correcting text preserves the original transcription
and review history and marks analysis stale. Run analysis again to refresh
derived findings. The worker limits PDF OCR to 20 regions per file and
observations to 10000. Cache entries are scoped to the owner, content,
Tesseract version, language selection and preprocessing version. Clear the
owner cache when replacing traineddata without changing the engine version.

## Historical links

Set `HISTORICAL_CASE_LINKING_ENABLED=true`. Investigators can index existing
records from Related Historical Cases. The API indexes at most 200 records per
request and returns a cursor for resumption. Analysis indexes new records
when enabled. Guest and demo cases are excluded. Matching is exact within the
owner workspace. Email domain case is normalized, phone numbers require an
explicit + country code, and account and transaction identifiers require
institution or provider labels. UPI IDs and file SHA-256 hashes are also
supported. Shared identifiers and identical files require review and do not
prove identity or independent corroboration.

Accepted and rejected links retain review history. OCR corrections invalidate
affected suggestions. Source records remain separate. Accepted relationships
appear in the dossier and permitted links are included as untrusted assistant
context with source IDs. Historical links do not change readiness scores.

Set either flag to `false` and restart the corresponding processes to disable
it. Stop the OCR worker when disabling OCR. Additive tables and existing
evidence and reviews remain in place. Startup uses the existing SQLAlchemy
create-all and additive migration mechanism. Test migrations on a copy of the
database before enabling in a deployment. No cloud configuration is changed.

## Evaluation

Prepare a local UTF-8 JSON manifest with image paths relative to the manifest,
labelled normalized critical fields and known case links. For example

```json
{
  "images": [
    {"id": "a", "path": "a.png", "critical_fields": [["email", "a@example.com"]]},
    {"id": "b", "path": "b.png", "critical_fields": [["email", "a@example.com"]]}
  ],
  "true_links": [["a", "b"]]
}
```

From backend run `python -m tools.evaluate_image_links manifest.json`.
Measure representative scans, screenshots, rotations and poor-quality images.
The script reports critical-field exact match, false and missed links,
latency and Python allocation peak. Measure native worker and Tesseract peak
RSS with the host process monitor as well. Evaluate link labels independently
of matching identifiers. The script is a small offline evaluation, not a
production accuracy claim.

## Limitations

The image/IPDR shared bridge samples the first 256 IPDR records; specialist
analysis still uses all records. PDF regions overlapping embedded text are
skipped. OCR and indexing require explicit worker operation and historical
backfill respectively. Review the stale-analysis indicator and rerun analysis
after corrections. No representative OCR accuracy or production memory
benchmark has been established.

## Validation record

- Baseline archive, auth/guest, IPDR and API tests: 26 passed in 110.11 s.
  The initial run with the default Windows temporary path failed on path
  length. A short pytest basetemp resolved it.
- The same selected suite after implementation: 26 passed in 107.71 s.
  These wall times are not a controlled performance benchmark.
- Final selected backend suite including detection cadence and extensions:
  41 passed in 117.85 s. Subsequent extension and Sarvam tests: 13 passed.
- SQLite additive migration on a legacy fixture passed, including repeat
  migration and preservation of the existing case row.
- Frontend build passed with a placeholder HTTPS `VITE_API_BASE`. Lint
  passed with warnings. Vitest passed 45 tests across 7 files.
- Real Tesseract, PostgreSQL migrations, production storage, representative
  OCR accuracy and native peak memory were not validated in this environment.
- Mixed IPDR and image processing was tested with a fixture OCR provider.
  Mixed structured-log/image integration and report/assistant source rendering
  still need dedicated end-to-end tests before enabling the flags.
