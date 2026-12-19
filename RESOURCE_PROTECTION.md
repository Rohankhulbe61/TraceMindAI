# TraceMind AI — Resource Protection & Capacity Safeguards

## 1. Threat Model & Azure Baseline

TraceMind AI runs on **Azure Container Apps (Azure for Students)** with CPU-only PyTorch (`all-MiniLM-L6-v2` + `spacy:en_core_web_sm`), `--workers 1`, and a single default concurrent ML analysis slot. Without shared admission control, quotas, interactive caching, and bounded queues, concurrent evaluators can trigger OOM kills, CPU starvation, or storage exhaustion.

## 2. Preserved Default Quotas (`backend/app/config.py`)

### Per-Guest Defaults (Preserved)
| Limit | Setting | Default |
| --- | --- | ---: |
| Investigations | `GUEST_MAX_INVESTIGATIONS` | `5` |
| Files per investigation | `GUEST_MAX_FILES_PER_INVESTIGATION` | `20` |
| Max single file size | `GUEST_MAX_FILE_SIZE_MB` | `10` MB |
| Total workspace storage | `GUEST_MAX_TOTAL_STORAGE_MB` | `100` MB |
| Analyses per hour | `GUEST_MAX_ANALYSES_PER_HOUR` | `10` |
| Analyses per day | `GUEST_MAX_ANALYSES_PER_DAY` | `25` |
| Concurrent analyses | `GUEST_MAX_CONCURRENT_ANALYSES` | `1` |
| Reports per hour | `GUEST_MAX_REPORTS_PER_HOUR` | `10` |
| API requests per minute | `GUEST_MAX_API_REQUESTS_PER_MINUTE` | `120` |
| Records per analysis | `GUEST_MAX_RECORDS_PER_ANALYSIS` | `5000` |
| Extracted archive size | `GUEST_MAX_ARCHIVE_EXTRACTED_SIZE_MB` | `50` MB |
| Archive file count | `GUEST_MAX_ARCHIVE_FILES` | `20` |
| Workspace expiry | `GUEST_WORKSPACE_EXPIRY_HOURS` | `24` hours |

### Global & Aggregate Defaults
| Limit | Setting | Default | Notes |
| --- | --- | ---: | --- |
| Global concurrent analyses | `GLOBAL_MAX_CONCURRENT_ANALYSES` | `1` | Keep `1` on 2 vCPU / 4 GiB |
| Global queued analyses | `GLOBAL_MAX_QUEUED_ANALYSES` | `5` | Returns `429 ANALYSIS_QUEUE_FULL` |
| Global guest analyses/hour | `GLOBAL_GUEST_ANALYSES_PER_HOUR` | `40` | Protects investigator headroom |
| Global guest analyses/day | `GLOBAL_GUEST_ANALYSES_PER_DAY` | `150` | Daily CPU budget guard |
| Global guest storage | `TRACEMIND_GLOBAL_GUEST_STORAGE_MB` | `1024` MB | Includes active staging reservations |
| Global guest uploads/hour | `TRACEMIND_GLOBAL_GUEST_UPLOADS_PER_HOUR` | `200` | Configurable aggregate guard |
| Global guest reports/hour | `TRACEMIND_GLOBAL_GUEST_REPORTS_PER_HOUR` | `50` | Configurable aggregate guard |
| Max multipart request | `TRACEMIND_MAX_REQUEST_MB` | `105` MB | Checked against actual bytes read |
| Stale job timeout | `ANALYSIS_JOB_STALE_SECONDS` | `600` s | Heartbeat renews every `min(15, stale/3)` s |
| Workspace op lease TTL | `TRACEMIND_WORKSPACE_OPERATION_TTL_SECONDS` | `300` s | Auto-expires crashed operation leases |
| Interactive cache TTL | `TRACEMIND_INTERACTIVE_CACHE_TTL_SECONDS` | `1800` s | Invalidated on data version change |
| Local report cache TTL | `TRACEMIND_LOCAL_REPORT_TTL_SECONDS` | `3600` s | Replica-local PDF sweep |
| Local evidence cache TTL | `TRACEMIND_LOCAL_EVIDENCE_CACHE_TTL_SECONDS` | `3600` s | Cloud-backed copies only |
| Auth user deletion interlock | `TRACEMIND_ALLOW_AUTH_USER_DELETION` | `false` | Safety interlock for Auth deletion |

> **Review Note**: The aggregate defaults (`1024 MB` storage, `200` uploads/hr, `50` reports/hr) are conservative starting values chosen to fit free/student tiers and remain fully configurable via Azure environment variables.

## 3. Quota Accounting Semantics

- `RESERVED`: admitted queued analysis job (charged atomically with job creation).
- `RUNNING`: claimed active analysis job.
- `COMPLETED` / `FAILED`: terminal states **retain consumption** across hourly and daily rolling windows (stale recoveries also become `FAILED` and remain charged).
- `RELEASED`: unused queued reservation released when a queued job is cancelled.
- `UPLOAD`: charged **only after** storage limits pass; confirming a previously authorized/previewed archive stage (`replacing_stage`) does not double-charge.
- `REPORT`: charged on PDF generation under `workspace_operation`; global `reports` advisory lock is released before ReportLab rendering begins so concurrent users do not serialize PDF rendering.
- Workspace deletion detaches `investigation_id`/`job_id` links while keeping `QuotaReservation` rows through the 24-hour rolling window so deleting and recreating guest workspaces cannot bypass global quotas.

## 4. Distributed Concurrency, Job Queue & Stage Progress

- PostgreSQL transaction advisory locks (`pg_advisory_xact_lock`) serialize admission, claims, and stale recovery (`with_for_update(skip_locked=True)` on PostgreSQL).
- A 5-second background poll (`poll_queue`) discovers persisted queued jobs independently of browser polling and runs replica-local cleanup every 10 minutes.
- Priority scheduling gives investigators a 5-minute advantage while aging guests toward the front so guests do not starve.
- Synchronous `/api/analysis/{id}/run` and `/api/demo/load` enforce the same queue fairness, concurrency, and quota guards.
- `analysis_orchestrator` reports persisted stage transitions (`EXTRACTING_ENTITIES`, `CORRELATING_EVIDENCE`, `BUILDING_TIMELINE`, `ANALYZING_CONSISTENCY`, `CLASSIFYING_FINDINGS`, `ENTITY_RESOLUTION`, `DETECTING_GAPS`, `BUILDING_NARRATIVE`, `PERSISTING_RESULTS`). Each stage callback renews `heartbeat_at` and aborts immediately with `LeaseLostError` if the lease is lost.

## 5. Interactive ML Protection

- `interactive_guard.py` uses PostgreSQL session-scoped `pg_try_advisory_lock` (process `BoundedSemaphore(1)` on SQLite) so interactive ML requests do not pile up on 2 vCPU or hold DB transactions open.
- Cached results live in `interactive_caches`, scoped strictly by `(owner_uid, investigation_id, cache_key, data_version)`.
- Ordinary read-only exploration (timeline, findings, narrative, readiness, semantic/NL search, graphs) remains accessible when analysis quotas are exhausted or `GUEST_ML_ENABLED=false`.
- Timeline insights gracefully degrade to temporal-only output (`clustering_backend: "deferred-busy"`) when the interactive ML slot is busy.
- `q` search query parameters are bounded to `max_length=256`.

## 6. Emergency Controls Behavior

| Switch | Effect on New Requests | Effect on Existing Queued / Running Jobs |
| --- | --- | --- |
| `GUEST_MODE_ENABLED=false` | Denies all guest API access (`403`/`503`) | Queued guest jobs cancelled (`RELEASED`) before claim; running jobs finish or fail safely on restart |
| `GUEST_ML_ENABLED=false` | Blocks guest sync/queued analysis, demo load, gap refresh, narrative regenerate (`503`) | Queued guest jobs cancelled (`RELEASED`) before claim; read-only exploration stays available |
| `GUEST_UPLOADS_ENABLED=false` | Blocks guest uploads, archive sessions/previews/imports, demo load (`503`) | Existing jobs unaffected |
| `GUEST_REPORTS_ENABLED=false` | Blocks guest PDF report generation (`503`) | Existing jobs unaffected |
| `TRACEMIND_ANALYSIS_ACCEPTING_JOBS=false` | Pauses all new sync and queued analysis submissions (`503`) | Already-queued and running jobs continue to completion unless paused by guest switches |

## 7. Known Limitations

1. `rate_limit_service.py` per-minute HTTP windows remain process-local (exact with 1 replica / `--workers 1`). Database-backed quotas govern expensive operations across replicas.
2. Queue polling requires at least 1 running API replica (`minReplicas=1`). Scale-to-zero pauses queue pickup until a request wakes the container.
3. Application quotas and replica limits bound workload, not cloud invoices — configure Azure budget alerts separately.
