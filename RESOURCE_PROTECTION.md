# TraceMind AI — Resource Protection & Azure Capacity Safeguards

## 1. Threat Model & Azure Baseline

TraceMind AI runs on **Azure Container Apps (Azure for Students)** with:
- **2 vCPU / 4 GiB RAM**, single worker (`--workers 1` in `backend/Dockerfile.azure`)
- CPU-bound ML inference (`all-MiniLM-L6-v2` + `spacy:en_core_web_sm`), averaging **~28.64s** for the 906-record synthetic dataset (`173.7 KB`).

Without queued execution and atomic quotas, concurrent evaluators could trigger OOM kills, CPU starvation, database lock contention, or storage exhaustion.

---

## 2. Layered Resource Safeguards

### 2.1 Per-User & Conservative Per-IP Rate Limiting (`backend/app/services/rate_limit_service.py`)
- Sliding 60-second window per authenticated `uid` and per client IP:
  - `GUEST_MAX_API_REQUESTS_PER_MINUTE=120`
  - `INVESTIGATOR_MAX_API_REQUESTS_PER_MINUTE=300`
  - `IP_RATE_LIMIT_PER_MINUTE=600` (kept generous so evaluators sharing college/institutional Wi-Fi are not blocked)
- `X-Forwarded-For` is ignored unless `TRACEMIND_TRUST_PROXY_HEADERS=true`.
- Exceeded limits return `HTTP 429` with `Retry-After`.

### 2.2 Atomic Quota Reservations (`backend/app/services/quota_service.py`)
- Tracked in the PostgreSQL/SQLite `quota_reservations` ledger table (`RESERVED` -> `COMPLETED` / `FAILED` / `RELEASED`).
- Protected by `_QUOTA_LOCK` in-process and PostgreSQL transaction-scoped advisory locks (`SELECT pg_advisory_xact_lock(:k)`) on PostgreSQL so simultaneous submissions cannot oversubscribe hourly/daily/global ML or PDF report quotas.
- If a queued job is cancelled (`POST /api/analysis/jobs/{job_id}/cancel`) or never starts, its reservation status flips to `RELEASED` and does not permanently consume quota.

### 2.3 Bounded ML Analysis Job Queue (`backend/app/services/analysis_job_service.py`)
- **Endpoints**:
  - `POST /api/analysis/{investigation_id}/jobs` -> Enqueues job (`202 Accepted`) or returns existing active/idempotent job (`200 OK`).
  - `GET /api/analysis/{investigation_id}/jobs/active` -> Restores running/queued job state across navigation/refresh.
  - `GET /api/analysis/jobs/{job_id}` -> Polls status, stage, `queue_position`, `elapsed_seconds`, `queue_wait_seconds`.
  - `POST /api/analysis/jobs/{job_id}/cancel` -> Cancels a `QUEUED` job and releases its quota reservation.
  - `POST /api/analysis/{investigation_id}/run` -> Preserved synchronous path using the same concurrency/quota reservation guards.
- **Fair Priority Scheduling**: Approved `investigator` jobs dequeue ahead of `guest` jobs; FIFO within each tier.
- **Duplicate & Rapid-Click Prevention**: Rejects/deduplicates an already `QUEUED`/`RUNNING` job for the same `(investigation_id, owner_uid)` and checks recent `idempotency_key` submissions within 5 minutes.
- **Bounded Queue**: `GLOBAL_MAX_CONCURRENT_ANALYSES=1` and `GLOBAL_MAX_QUEUED_ANALYSES=5` prevent unbounded backlog (`429 ANALYSIS_QUEUE_FULL` with `Retry-After: 20`).
- **Abandoned / Stale Job Recovery**: `recover_stale_jobs()` marks `RUNNING` jobs whose `heartbeat_at` exceeds `ANALYSIS_JOB_STALE_SECONDS=600` as `FAILED` (`STALE_RECOVERED`), automatically freeing the slot if a container restarts mid-run.

### 2.4 Global Guest Capacity Caps
- `GLOBAL_GUEST_ANALYSES_PER_HOUR=40`
- `GLOBAL_GUEST_ANALYSES_PER_DAY=150`
- Keeps total guest CPU time bounded while leaving burst capacity available for approved team investigators.

### 2.5 Upload, Extraction & Parsing Caps
- Enforced before expensive parsing/storage:
  - Guest max file size: `10 MB`; Investigator max: `50 MB`.
  - Guest max files per investigation: `20`; total workspace storage: `100 MB`.
  - Guest max archive extracted size: `50 MB`, max archive files: `20` (path-traversal, symlink, nested archive, encryption, compression-ratio, and magic-header checks remain enforced in `archive_service.py`).
  - Guest max extracted records per analysis: `5000` (sufficient for the 906-record benchmark dataset while preventing oversized log bombs).
  - Guest max reports/hour: `10` (Investigator: `30`).

---

## 3. Recommended Settings by Environment

| Setting | Default (Safe Initial) | Evaluation Day (High Traffic) | Notes |
|---|---:|---:|---|
| `GLOBAL_MAX_CONCURRENT_ANALYSES` | `1` | `1` (keep `1` on 2 vCPU / 4 GiB) | Prevents PyTorch/MiniLM OOM on single container |
| `GLOBAL_MAX_QUEUED_ANALYSES` | `5` | `8`–`10` | Higher values increase wait times (~30s/job) |
| `GLOBAL_GUEST_ANALYSES_PER_HOUR` | `40` | `60` | ~30 min total CPU ML time/hr on 2 vCPU |
| `GLOBAL_GUEST_ANALYSES_PER_DAY` | `150` | `250` | Tune after checking Azure metrics |
| `GUEST_MAX_ANALYSES_PER_HOUR` | `10` | `10` | Prevents single evaluator monopolizing queue |
| `GUEST_MAX_CONCURRENT_ANALYSES` | `1` | `1` | Prevents parallel spam from one session |
| `ANALYSIS_JOB_STALE_SECONDS` | `600` | `600` | Must exceed worst-case multi-file ML duration |

---

## 4. Known Architecture Limitations

1. **Process-Local Sliding Window Rate Limits**: `rate_limit_service.py` stores 60-second request counters in process memory. On `--workers 1` with 1 replica this is exact; if Azure Container Apps scales to `N` replicas, each replica enforces the per-minute limit independently. Expensive ML/PDF quotas use database-backed `QuotaReservation` + PostgreSQL advisory locks, which **do** enforce limits across replicas.
2. **Thread-Based Queue Dispatcher**: `_pump_queue` spawns daemon worker threads inside the active FastAPI container (`--workers 1`). If Azure Container Apps scales to zero or restarts the container while a `RUNNING` job is active, that in-memory thread ends and `recover_stale_jobs` clears the slot after `ANALYSIS_JOB_STALE_SECONDS`. Evaluators can re-submit safely.
3. **No Paid Cache/Queue Brokers**: Avoided Azure Redis / Service Bus by design; uses existing Supabase PostgreSQL + SQLAlchemy.
