# TraceMind AI — Optimization Changelog

All changes implemented on branch `azure-ml-optimization` (branched from `origin/azure-test` `9aca0ef`).

---

## 1. Profiling & Benchmarking Instrumentation
- `backend/app/config.py`: Added `performance_metrics: bool = False` (`TRACEMIND_PERFORMANCE_METRICS`).
- `backend/app/services/performance.py`: Added request-scoped `profile`, `stage`, `timed` instrumentation and SQLAlchemy cursor timing hooks recording aggregate stage timings and SQL read/write counts without logging sensitive evidence, parameters, or SQL text.
- `backend/scripts/benchmark_analysis.py`: Added reproducible isolated SQLite cold/warm benchmark requiring active `sentence-transformers:all-MiniLM-L6-v2` and `spacy:en_core_web_sm`, verifying SHA-256 integrity and `event_id` parsing completeness.

## 2. ML & NLP Optimizations (Zero Capability Downgrade)
- `backend/app/services/analysis_orchestrator.py`:
  - Batched spaCy inference via `nlp.pipe(..., batch_size=64)` with unique-snippet deduplication and shared `Doc` reuse between `extract_nlp_signals` and `extract_entities_for_record`.
  - Wrapped pipeline execution in `reuse_record_vectors()` context.
- `backend/app/services/embedding_service.py`:
  - Added thread-safe `_ST_LOCK` model loader, `TOKENIZERS_PARALLELISM=false`, and `torch.set_num_threads(OMP_NUM_THREADS)` cap for 2 vCPU.
  - Added `torch.inference_mode()` + `batch_size=32` encoding and unique-text deduplication in `encode_texts_batch` and `ensure_record_embeddings`.
  - Added per-request `_record_vectors` and `_domain_predictions` ContextVars to eliminate redundant neural/logreg passes across `timeline`, `consistency`, `gaps`, and `narrative`.
  - Returned NumPy `ndarray` directly from `pairwise_cosine_matrix` (avoiding `O(N²)` Python float list conversion).
- `backend/app/services/ai_models.py`:
  - Added per-request domain classifier cache lookup inside `classify_domain_texts` (keyed by domain, label schema, and embedding backend status).
  - Extracted and cached `LogisticRegression` weights/intercept (`_ER_WEIGHTS_CACHE`) in `_get_er_classifier()` so `score_entity_pair_ml` evaluates exact sigmoid probabilities without per-pair sklearn validation overhead.
  - Extended `cluster_texts_semantically` to accept `precomputed_vecs` to avoid re-encoding.
- `backend/app/services/entity_resolution_service.py`:
  - Vectorized `_character_similarity` corpus fitting per node using exact pair multiplicity instead of fitting `TfidfVectorizer` on `O(N²)` expanded pairs.
  - Excluded `IP_ADDRESS` from MiniLM context encoding (IPs have no cross-ID semantic/fuzzy resolution path) and added `SequenceMatcher.quick_ratio()` early exit.
- `backend/app/services/correlation_service.py`:
  - Short-circuited pairwise scoring when all records belong to a single `evidence_id` (while still populating/caching embeddings).
  - Precomputed per-record entity key sets and fuzzy flags before the `O(N²)` loop.
- `backend/app/services/timeline_service.py` & `backend/app/api/timeline.py`:
  - Added early `break` (`delta_sec > 60`) in `_consolidate_cross_source_events` on sorted timestamps (`O(N²)` -> `O(N)`).
  - Seeded `reuse_record_vectors()` from persisted `EvidenceRecord.embedding_json` inside `GET /api/timeline/{investigation_id}` so timeline insights cluster without re-running MiniLM inference.
- `backend/app/services/consistency_service.py`, `deduplication_service.py`, `gap_detection_service.py`, `narrative_service.py`:
  - Precomputed entity/index maps to remove `O(N²)` nested scans (`consistency_service` Section 1b, `gap_detection_service` Sections 3 & 8).
  - Removed unused `cf_sem_clusters` clustering pass in `deduplication_service.py` and reused `corr_vecs`.
  - Capped LexRank candidate pool at 120 evenly-sampled items in `narrative_service._rank_cites_salience` to prevent 400k-edge `nx.pagerank` overhead on large log files.
- `backend/app/main.py` & `backend/Dockerfile.azure`:
  - Added non-blocking daemon preloading of spaCy + SentenceTransformer during FastAPI startup lifespan (skipped in Vercel serverless and `pytest`).
  - Set `OMP_NUM_THREADS=2`, `MKL_NUM_THREADS=2`, `OPENBLAS_NUM_THREADS=2`, `TOKENIZERS_PARALLELISM=false` in `backend/Dockerfile.azure`.

## 3. Database & API Query Optimizations
- `backend/app/api/investigations.py`: Replaced `N+1` `_enrich_investigation` per-row queries in `list_investigations` with correlated scalar subqueries.
- `backend/app/api/evidence.py`: Added `_enrich_evidence_list` `GROUP BY` record counts to eliminate `N+1` queries in `list_evidence` and `upload_evidence`; switched multi-file upload to single commit.
- `backend/app/api/system.py`: Consolidated 7 `ECVEFinding` `COUNT` queries into 1 `GROUP BY` query and removed `N+1` loops in `get_dashboard_metrics`.
- `backend/app/services/analysis_orchestrator.py`, `entity_resolution_service.py`, `deduplication_service.py`, `gap_detection_service.py`, `readiness_service.py`:
  - Projected only needed columns when snapshotting prior review states.
  - Switched per-row `db.add()` + intermediate `db.flush()` loops to batched `db.add_all()` / `db.bulk_save_objects()` with single end-of-pipeline commit.
- `backend/app/models/entities.py` & `backend/app/database.py`: Added 5 non-destructive composite indexes (`CREATE INDEX IF NOT EXISTS`) on `evidence_records`, `timeline_events`, `ecve_findings`, `entity_resolution_candidates`, and `evidence_gaps`.

## 4. Analysis Quality & Forensic Accuracy Fixes
- `backend/app/services/extraction_service.py`:
  - Fixed `_extract_txt` to split wrapped `[ISO-8601] event_id=...` log blocks mid-line (`_EVENT_START` / `_event_blocks`) and preserve full text (`max_length=len(raw_text)`).
  - Marked unambiguous dataset framing headers (`TRACEMIND AI —`, `INVESTIGATION SCENARIO`, `ENTITY REFERENCE`, `EVENT RECORDS`, `ANALYST NOTES`, `END OF SYNTHETIC DATASET`) as `is_metadata_header=True` when structured `log_event_id` blocks are present.
- `backend/app/services/entity_service.py`:
  - Extracted `user=<username>` cleanly on structured log records (`structured_log_field`) so every IP event retains user attribution.
  - Fixed `machine_fields` regex (`LOG_KV_RE`) and overlap detection (`not (end_char <= start or start_char >= end)`) so spaCy NER does not emit mangled `key=value`, `PROCESS_START`, or truncated ISO date entities.
  - Excluded CIDR subnet prefixes (e.g., `10.20.0.0/16`) from `IP_ADDRESS` extraction.
- `backend/app/services/timeline_service.py`:
  - Boosted `SYSTEM_LOG` prior for `type=DATA_TRANSFER` / `bytes=... protocol=...` network telemetry so outbound data transfers are not misclassified as financial wire transactions.
- `backend/app/services/consistency_service.py`:
  - Filtered RFC1918 private-to-private IP pairs lacking distinct locations and excluded `VPN_CONNECT` `assigned_ip` vs `src_ip` pairs from false `IP_SHIFT` alerts, while prioritizing external/public IP anomalies (`185.199.110.42`).

## 5. Frontend UX & Large-Case Rendering
- `frontend/src/pages/EvidenceRepositoryPage.tsx` & `frontend/src/types/api.ts`: Added duplicate-run ref guard, live elapsed timer (`AnalysisElapsed`), live status banner (no fake percentages), error dismissal banner, and post-analysis completion summary card.
- `frontend/src/pages/ChronoTracePage.tsx`: Capped Horizontal Event Sequence Strip to 50 items (prioritizing discrepancy-flagged events) to keep DOM fast on 900+ event cases.
- `frontend/src/components/EvidenceViewerModal.tsx`: Added 25-record pagination (`PaginationBar`) with automatic page jump to highlighted record/location.
- `frontend/src/pages/EvidenceIntelligencePage.tsx` & `frontend/src/pages/EvidenceXPage.tsx`: Added `PaginationBar` pagination (10 per page) for ER candidates, correlated findings, and consistency findings.

## 6. Test & Dev Hygiene
- `backend/tests/conftest.py` & `backend/app/services/demo_service.py`: Prevented local startup/tests from overwriting tracked `backend/sample_data/*` files on Windows.
- `backend/tests/test_analysis_optimization.py`: Added 9 unit & API regression tests covering wrapped TXT parsing, single-file correlation short-circuit, machine-log NER filtering, dataset framing headers, private-subnet IP shift filtering, ER weight cache equivalence, and timeline embedding reuse.
