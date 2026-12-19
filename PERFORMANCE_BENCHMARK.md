# TraceMind AI — Performance Benchmark Report

## 1. Benchmark Environment & Methodology

- **Test Dataset:** `TraceMind_Synthetic_Forensic_Test_Dataset.txt` (177,820 bytes / 173.65 KB, 900 synthetic log events `EVT-00001`..`EVT-00900` plus framing headers/notes).
- **Local Machine Benchmark Harness:** `backend/scripts/benchmark_analysis.py` running `POST /api/analysis/{id}/run` against an isolated temporary SQLite DB with **both full ML engines active** (`sentence-transformers:all-MiniLM-L6-v2` offline + `spacy:en_core_web_sm+forensic_regex`), `OMP_NUM_THREADS=2`, `MKL_NUM_THREADS=2`, `TOKENIZERS_PARALLELISM=false`.
- **Cloud Target Reference:** Azure Container Apps (`2 vCPU, 4 GiB RAM`, Central India, single worker) + Supabase PostgreSQL (Europe).

---

## 2. Before vs. After Performance Comparison

| Scenario | `origin/azure-test` (Baseline) | `azure-ml-optimization` (Final) | Speedup |
| --- | --- | --- | --- |
| **Synthetic TXT Cold Process Run** (incl. loading spaCy + MiniLM from disk) | **221.74 s** | **38.28 s** | **5.79x** |
| **Synthetic TXT Pre-Warmed Server Cold-DB Run** (models preloaded at boot, 0 cached DB embeddings) | N/A | **25.75 s** | **8.61x** vs cold baseline (<30s target met) |
| **Synthetic TXT Warm Re-Analysis Run** | **168.62 s** | **5.25 s** | **32.12x** |
| **Azure Reported Baseline (from prompt)** | ~144 s | *Not deployed (deployment awaits approval)* | — |
| **8-File Multi-Source Demo Ingest + Full Cross-Source Analysis** (39 records, 137 entities, 119 ECVE) | N/A | **5.99 s** (5.84 s analysis) | — |

---

## 3. Stage-by-Stage Profiling Breakdown (`azure-ml-optimization`)

Measured with `TRACEMIND_PERFORMANCE_METRICS=true` (`backend/app/services/performance.py`, logging only durations and aggregate SQL read/write counts — zero sensitive evidence or SQL parameter logging):

| Stage / Metric | Cold Process Run | Pre-Warmed Server Cold-DB Run | Warm Re-Analysis Run |
| --- | --- | --- | --- |
| `evidence_preprocessing` (upload extraction) | 0.099 s | 0.270 s | — |
| `get_spacy_nlp` | 3.939 s | 0.002 s | 0.001 s |
| `entity_extraction` (incl. `get_spacy_nlp`) | 7.898 s | 3.891 s | 3.532 s |
| `get_embedding_model` | 7.467 s | 0.0001 s | 0.00004 s |
| `ensure_record_embeddings` (incl. `get_embedding_model`) | 28.137 s | 19.667 s | 0.011 s |
| `discover_cross_source_correlations` | 28.138 s | 19.668 s | 0.012 s |
| `reconstruct_timeline` | 0.526 s | 0.583 s | 0.449 s |
| `analyze_consistency` | 0.197 s | 0.178 s | 0.067 s |
| `build_ecve_findings` | 0.043 s | 0.040 s | 0.037 s |
| `generate_entity_resolution_candidates` | 1.026 s | 0.945 s | 0.648 s |
| `build_finding_groups` | 0.075 s | 0.070 s | 0.072 s |
| `detect_evidence_gaps` | 0.036 s | 0.033 s | 0.032 s |
| `build_investigation_narrative` | 0.140 s | 0.129 s | 0.126 s |
| `compute_readiness_assessment` | 0.017 s | 0.015 s | 0.004 s |
| `commit` | 0.103 s | 0.098 s | 0.023 s |
| **SQL Query Counts (`read` / `other`)** | **15 / 23** | **15 / 23** | **13 / 15** |
| **Total Analysis Duration** | **38.28 s** | **25.75 s** | **5.25 s** |

---

## 4. Analysis Output Quality Comparison (Same 173.65 KB Dataset)

| Output Metric | Azure Baseline | `origin/azure-test` (Local) | `azure-ml-optimization` (Final) | Reason for Change |
| --- | --- | --- | --- | --- |
| `records_analyzed` | 1,002 | 1,002 | **906** | Fixed multiline `[timestamp] event_id=...` splitting (6 doc blocks + 900 events). |
| `entities_extracted` | 2,771 | 2,771 | **1,672** | Clean `user=` extraction; eliminated `key=value` spaCy NER noise, truncated dates, and CIDR `10.20.0.0/16` match. |
| `timeline_events_created` | 1,000 | 1,000 | **900** | Exact 1:1 match with `EVT-00001`..`EVT-00900`; framing headers excluded from timeline. |
| `consistency_findings_created` | 51 | 51 | **2** | Eliminated private-subnet & `assigned_ip` false positives; preserved real external IP `185.199.110.42` shifts for `finance.user`. |
| `ecve_findings_created` | 1,022 | 1,022 | **905** | 903 `OBSERVED_FACT` + 2 `INVESTIGATIVE_HYPOTHESIS`. |
| `entity_candidates_created` | 1,243 | 1,243 | **0** | Eliminated false alias candidates between mangled `=finance.user src_ip=...` spans. |
| `finding_groups_created` | 14 | 14 | **0** | No duplicate consistency alerts left to collapse. |
| `evidence_gaps_detected` | 1,301 | 1,301 | **0** | Eliminated 1,298 false `UNRESOLVED_ENTITY_REFERENCE` gaps (clean `user=` IP attribution), false `MISSING_TIMESTAMP` on doc headers, and false `DATA_TRANSFER` transaction gaps. |
| `readiness_label` | `Significant evidence gaps` | `Significant evidence gaps` | **`Review recommended`** | Reflects unreviewed findings/hypotheses without fabricated gap inflation. |
| `embedding_backend` | `all-MiniLM-L6-v2` | `all-MiniLM-L6-v2` | `sentence-transformers:all-MiniLM-L6-v2` | Full neural engine preserved. |
| `nlp_backend` | `en_core_web_sm+forensic_regex` | `en_core_web_sm+forensic_regex` | `spacy:en_core_web_sm+forensic_regex` | Full spaCy NLP preserved. |
