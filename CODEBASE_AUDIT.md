# TraceMind AI — Complete Codebase Audit

**Branch audited:** `origin/azure-test` (`9aca0ef`) -> optimized on `azure-ml-optimization`  
**Audit scope:** Backend (`FastAPI`, `SQLAlchemy`, ML/NLP services, storage, ingestion, reporting), Frontend (`React`, `TypeScript`, `Vite`, `@xyflow/react`), CI/CD (`.github/workflows/`), Docker (`backend/Dockerfile.azure`, `.dockerignore`).

---

## 1. Architecture Summary

| Layer | Technology & Location | Notes |
| --- | --- | --- |
| **Frontend** | React 19 + TypeScript + Vite (`frontend/src/`) | Lazy-loaded routes in `App.tsx`; Recharts analytics; ReactFlow + Dagre relationship graph (`EvidenceGraphCanvas.tsx`). |
| **Backend API** | FastAPI + SQLAlchemy 2 (`backend/app/main.py`, `backend/app/api/`) | Single-worker `uvicorn` in `backend/Dockerfile.azure` (`--workers 1`); serialized writes via `db_write_lock` (`RLock`). |
| **ML / NLP** | `sentence-transformers:all-MiniLM-L6-v2` + `spacy:en_core_web_sm` + `scikit-learn` (`ai_models.py`, `embedding_service.py`, `entity_service.py`) | CPU-only PyTorch; graceful TF-IDF / regex fallbacks when heavy ML deps are absent. |
| **Database** | SQLite (dev/tests) / Supabase PostgreSQL (`psycopg3`, `database.py`) | `pool_size=5`, `max_overflow=5`, `pool_pre_ping=True`, `prepare_threshold=None` for PgBouncer compatibility. |
| **Object Storage** | Local disk / Supabase private bucket / Vercel Blob (`storage_service.py`) | Immutable originals + isolated working copies (`originals/`, `working/`). |
| **CI/CD** | `.github/workflows/azure-deploy.yml`, `.github/workflows/azure-auth-test.yml` | GitHub OIDC auth; builds `backend/Dockerfile.azure`, runs offline ML & `test_engines.py` checks, pushes to ACR, updates `tracemind-api` on push to `azure-test`. |

---

## 2. Findings by Severity & Expected Impact

### Critical / High Severity

1. **Multiline Wrapped Log Parsing Bug (`backend/app/services/extraction_service.py`) — Measured**
   - **Finding:** `_extract_txt` checked `_starts_discrete_line(stripped)` per physical line. Wrapped log records like `reason=invalid_password [2026-12-18T08:05:20+00:00] event_id=EVT-00009 ...` split across lines mid-event, producing **1,002** records instead of 906 (6 framing blocks + 900 events) and misaligning timestamps and fields.
   - **Impact:** Corrupted record counts, inflated ECVE/timeline counts (1,000 vs 900), and broke provenance mapping.

2. **Machine Log NER Pollution & Cascading False Positives (`backend/app/services/entity_service.py`) — Measured**
   - **Finding:** Running `spacy` NER on `key=value` log lines produced mangled entities (`=finance.user src_ip=10.20.1.22`, `INFO message="Process`, `PROCESS_START`, truncated ISO dates, and `10.20.0.0` from `10.20.0.0/16`).
   - **Impact:** On the 900-event synthetic TXT dataset (`origin/azure-test`), this produced **2,771** entities, **1,243** spurious `EntityResolutionCandidate` pairs, and **1,298** false `UNRESOLVED_ENTITY_REFERENCE` gaps (1,301 total gaps), which drove **~770k** pairwise string/ML operations.

3. **Pairwise O(N²) Char N-Gram & Per-Pair `sklearn.predict_proba` Bottleneck (`entity_resolution_service.py`, `ai_models.py`) — Measured**
   - **Finding:** `generate_entity_resolution_candidates` expanded all entity pairs into `compute_char_ngram_similarities(str_pairs)` (fitting `TfidfVectorizer` on `2 * N_pairs` strings), embedded `IP_ADDRESS` context excerpts even though IP nodes never match via semantic context, and invoked `clf.predict_proba([features])` inside the `O(N²)` Python loop.
   - **Impact:** Major contributor to the **221.74s cold / 168.62s warm** baseline duration (`origin/azure-test`).

4. **Redundant SentenceTransformer & spaCy Invocations Across Pipeline Stages (`analysis_orchestrator.py`, `embedding_service.py`, `timeline_service.py`, `consistency_service.py`, `gap_detection_service.py`, `narrative_service.py`) — Measured**
   - **Finding:**
     - `nlp(snippet)` was called separately per record in `entity_service` and again in `extract_nlp_signals` (instead of batched `nlp.pipe()`).
     - `encode_texts_batch` and `classify_domain_texts` re-encoded the same record texts across `correlation`, `timeline`, `consistency`, `gaps`, `deduplication`, and `narrative`.
     - `narrative_service._rank_cites_salience` passed up to ~900 records into `rank_salient_records_lexrank_mmr`, building an ~395k-edge NetworkX graph for `nx.pagerank` just to pick `top_k=5`.
     - `GET /api/timeline/{id}` ran `cluster_texts_semantically` via MiniLM on all timeline events on every page fetch instead of reusing persisted `EvidenceRecord.embedding_json`.
   - **Impact:** Added tens of seconds on analysis runs and caused multi-second latency on `GET /api/timeline/{id}`.

5. **Single-File Cross-Source Correlation Waste (`correlation_service.py`, `consistency_service.py`) — Measured**
   - **Finding:** `discover_cross_source_correlations` and `analyze_consistency` computed `N x N` cosine matrices (`1002 x 1002`) and ran full `O(N²)` loops even when all records belonged to a single `evidence_id`.
   - **Impact:** Unnecessary matrix allocation and Python loop overhead on single-file cases.

### Medium Severity

6. **Cross-Region Database Round-Trips & N+1 Queries (`analysis_orchestrator.py`, `api/investigations.py`, `api/evidence.py`, `api/system.py`) — Measured (SQL counts) / Inferred (latency impact over Central India ↔ Europe)**
   - **Finding:**
     - `list_investigations` ran 4 `COUNT` queries per investigation (`N+1`).
     - `list_evidence` and `upload_evidence` ran `_enrich_evidence` (`SELECT COUNT(id) FROM evidence_records`) per file (`N+1`).
     - `get_dashboard_metrics` ran 7 separate `ECVEFinding` count queries plus a 3-query-per-investigation loop and per-item enrichment (`N+1`).
     - `analysis_orchestrator` issued multiple intermediate `db.flush()` calls and per-object `db.add()` loops across 2,000+ rows, and `upload_evidence` committed per file.
   - **Impact:** Each extra round-trip adds ~120–180 ms RTT between Azure Central India and Supabase Europe.

7. **Missing Composite Database Indexes (`models/entities.py`, `database.py`) — Measured**
   - **Finding:** High-frequency filters on `(investigation_id, ecve_level, review_status)`, `(investigation_id, timestamp_status)`, `(investigation_id, gap_category, resolution_status)`, `(investigation_id, verification_status)`, and `(investigation_id, evidence_id, record_index)` lacked composite indexes.

8. **IP-Shift & Framing-Header False Positives (`consistency_service.py`, `extraction_service.py`, `timeline_service.py`) — Measured**
   - **Finding:**
     - `consistency_service` flagged private RFC1918 subnet transitions (`10.20.1.14` vs `10.20.4.11`) and `VPN_CONNECT` `src_ip` vs `assigned_ip` (`10.20.1.14` vs `10.20.9.133`) as `"Concurrent/rapid IP and location shift"` with `"unspecified location"`.
     - Dataset framing blocks (`TRACEMIND AI — ...`, `INVESTIGATION SCENARIO`, `ENTITY REFERENCE`, `ANALYST NOTES`) were turned into undated `TimelineEvent`s, producing false `MISSING_TIMESTAMP` gaps.
     - `type=DATA_TRANSFER` telemetry (`bytes=... protocol=HTTPS`) was weighted toward financial `TRANSACTION`, producing false `MISSING_SUPPORTING_COMMUNICATION` gaps.

9. **Lazy Model Loading Thread-Safety & Cold-Start Latency (`embedding_service.py`, `entity_service.py`, `main.py`, `Dockerfile.azure`) — Measured**
   - **Finding:** `get_spacy_nlp()` and `get_embedding_model()` had no `threading.Lock()` guard and only loaded on the first analysis request (~11.4s combined), and `TOKENIZERS_PARALLELISM` / `OMP_NUM_THREADS` were not constrained for 2 vCPU.

10. **Frontend Large-Investigation Rendering Bottlenecks (`ChronoTracePage.tsx`, `EvidenceViewerModal.tsx`, `EvidenceIntelligencePage.tsx`, `EvidenceXPage.tsx`, `EvidenceRepositoryPage.tsx`) — Measured**
    - **Finding:** `ChronoTracePage` rendered all 900+ events in the horizontal sequence strip; `EvidenceViewerModal` rendered all 900+ record cards + entity badges at once; `EvidenceIntelligencePage` (ER candidates & correlations) and `EvidenceXPage` had no pagination; `EvidenceRepositoryPage` lacked an explicit live status panel and completion summary.

11. **Shared Local-Default Identity & Security Audit (`auth/local_workspace.py`, `utils/security.py`, `config.py`) — Audited**
    - **Finding:** All API routes resolve `get_current_user` to `local-default` without authentication headers (`verify_local_access` in `utils/security.py` is unused dead code referencing non-existent `settings.auth_enabled` / `settings.demo_access_token`). Deployment relies on Azure Container Apps IP restriction (`/32`) rather than application-level auth.
    - **Action:** Documented in `REMAINING_ISSUES.md`; preserved as requested without introducing a breaking auth redesign.

### Low Severity

12. **Dead Code & Startup Side Effects (`deduplication_service.py`, `demo_service.py`, `frontend/package.json`) — Measured**
    - `deduplication_service.py` computed `cf_sem_clusters` and `cf_group_id` without ever reading `cf_group_id`.
    - `write_sample_files_to_disk` overwrote tracked `backend/sample_data/*` on every local FastAPI startup/test, dirtying Git line endings and PDF binary headers.
    - Vite production bundle emits a >500 KB main chunk warning (`index-*.js` ~1,300 KB due to ReactFlow/Recharts).
