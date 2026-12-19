# Production Hardening Review

Branch: `feature/production-hardening` (based on `origin/azure-test` at `5eb8c35`). All changes are local and uncommitted. No pushes, live cloud configuration changes, credential rotations, networking changes, or scheduled-resource activations were performed.

## Implemented Engineering Controls

### 1. Vercel Frontend-Only & Destination Enforcement
- Root `vercel.json` builds `frontend/dist` and excludes `/api` from SPA fallback rewrites.
- `vite.config.ts` fails production builds when `VITE_API_BASE` is missing or not an HTTPS origin, and fails when `VITE_CAPTCHA_REQUIRED=true` without `VITE_TURNSTILE_SITE_KEY`.
- `frontend/src/api/client.ts` validates authenticated destinations via `destination.ts`, disables redirect following (`redirect: 'error'`), and uses a separate credential-free fetch (`credentials: 'omit'`) for signed Supabase upload URLs.

### 2. Interactive ML Coordination & Caching (`interactive_guard.py`)
- Workspace-scoped `interactive_caches` table caches `GET /api/timeline/{id}`, `GET /api/search/{id}/nl`, `GET /api/analysis/{id}/search`, and gap auto-detection markers keyed by `(owner_uid, investigation_id, cache_key, data_version)`.
- PostgreSQL session-scoped advisory try-locks (`pg_try_advisory_lock`) serialize concurrent interactive ML bursts without holding ORM transactions open (SQLite uses a process `BoundedSemaphore(1)` fallback).
- `GET /api/timeline/{id}` degrades gracefully to temporal-only insights (`clustering_backend: "deferred-busy"`) when the interactive ML slot is busy.
- `GET /api/gaps/{id}` auto-detects at most once per investigation `data_version`; `GET /api/readiness/{id}` returns persisted `ReadinessAssessment` rows and invalidates cleanly on reviews (`verification.py`), evidence changes (`evidence.py`), and analysis completion (`analysis_job_service.py`).
- `q` query parameters on semantic and NL search are capped at `max_length=256`.
- Read-only exploration never consumes analysis quota and remains accessible when `GUEST_ML_ENABLED=false` or quotas are exhausted.
- `POST /api/gaps/{id}/refresh` and `POST /api/narrative/{id}/regenerate` enforce `GUEST_ML_ENABLED`, `guard_evidence_mutation`, `workspace_operation`, and `acquire_interactive_ml_slot`.

### 3. Cleanup Lifecycle Safety & Account Conversion Protection (`cleanup_service.py`)
- Cross-replica `workspace_operations` lease table fences cleanup against in-flight uploads, archive sessions/previews/imports, PDF report exports, evidence/investigation deletions, gap refreshes, narrative builds/regenerations, and demo loads.
- `cleanup_guest_workspace` acquires `analysis`, `ws:{uid}`, `storage`, and `reports` advisory guards, checks running jobs, active `WorkspaceOperation` leases, and live signed upload capabilities, transitions the workspace to a `DELETING` tombstone before cancelling queued jobs and removing storage, reverts to `EXPIRED` on partial failures for idempotent retry, and retains `QuotaReservation` consumption history through the 24-hour rolling window.
- Non-anonymous logins for a `uid` with an existing `GuestWorkspace` record automatically transition it to `CONVERTED` (`supabase_auth.py`). Cleanup refuses `CONVERTED`, `LEGACY_LOCAL_UID`, `allowed_user_ids`, `workspace_members`, and non-guest `UserProfile` records.
- Supabase Auth Admin user deletion has no atomic delete-if-anonymous API. Automatic Auth deletion is disabled by default (`TRACEMIND_ALLOW_AUTH_USER_DELETION=false`), requires explicit opt-in during a window when anonymous conversion is suspended, and additionally checks empty email/phone, unconfirmed timestamps, and absence of non-anonymous identity providers.
- `DELETE /api/investigations/{id}` cleans up backing disk files, staging archives, PDF reports, and durable cloud objects after DB commit, and refuses deletion (HTTP 409) while a live signed-upload capability exists.
- `POST /api/evidence/upload` cleans up created disk/cloud files on DB rollback and ignores untrusted client-supplied `cloud_paths_json`.
- `POST /api/demo/load` executes inside `workspace_operation`, enforces investigation and upload quotas before executing sync analysis, and removes demo files if analysis fails.

### 4. Replica-Local File Cleanup (`local_file_cleanup_service.py`)
- Runs periodically (every 10 minutes) inside each API replica's existing queue poll loop (`poll_queue`) with no extra threads or paid services.
- Removes expired local `archive_staging/` dirs not referenced by active sessions/jobs/ops, old generated PDFs in `reports_output/`, expired `workspace_operations` leases, and ephemeral `originals/`/`working/` copies **only** when a durable `cloud_storage_path` exists and no active job/op references the investigation. Local-only files and DB SHA-256/provenance records are never removed.

### 5. Distributed Analysis Queue, Stage Progress & Early Lease-Loss Abort
- PostgreSQL transaction advisory locks coordinate admission, claims, and stale recovery (`with_for_update(skip_locked=True)` on PostgreSQL).
- `run_investigation_analysis` accepts `progress_callback` and persists real stage names (`EXTRACTING_ENTITIES`, `CORRELATING_EVIDENCE`, `BUILDING_TIMELINE`, `ANALYZING_CONSISTENCY`, `CLASSIFYING_FINDINGS`, `ENTITY_RESOLUTION`, `DETECTING_GAPS`, `BUILDING_NARRATIVE`, `PERSISTING_RESULTS`).
- Each stage callback renews `heartbeat_at` and checks lease ownership; losing the lease raises `LeaseLostError` immediately to abort wasted CPU and prevent publishing derived writes.
- `poll_queue` discovers persisted queued jobs every 5 seconds independently of browser polling.

### 6. Security Headers, CORS & CAPTCHA
- Security headers middleware adds `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`, and `Cache-Control: no-store` on `/api/*`.
- `cors_origin_list` strips wildcard `*` origins when credentials are enabled.
- `supabase_auth.py` caps `_USERINFO_CACHE` at 2,048 entries and requires an explicit `"authenticated"` role from `/auth/v1/user`.
- `GuestInitPage` (`/guest`) now renders `<Captcha />` and an explicit action button when CAPTCHA is enabled/required and no existing anonymous session exists, while still auto-restoring existing anonymous sessions without prompting for a new CAPTCHA.
- `Captcha.tsx` helpers moved to `captchaUtils.ts` to keep React Fast Refresh clean. `AuthContext.signInWithPassword` now returns the exact backend error message instead of a stale closure value.

### 7. Quota Accounting
- `QuotaReservation(UPLOAD)` is inserted **only after** storage limits pass and is not double-charged when confirming an archive import (`replacing_stage`).
- `POST /api/reports/{id}/generate` uses `workspace_operation` instead of holding the global `reports` advisory lock across PDF rendering.

## Verification Summary

| Suite / Check | Result | Notes |
| --- | --- | --- |
| Backend `pytest` (full) | 68 passed, 1 skipped | 3 initial failures fixed and re-verified (`3 passed in 30.69s`); `test_postgres_coordination.py` skipped locally (no local PostgreSQL on Windows; previous run on PostgreSQL 17 passed 3-process exclusion). 3 Starlette `HTTP_413_REQUEST_ENTITY_TOO_LARGE` deprecation warnings |
| Frontend `npm run build` | Passed (3.58s) | Placeholder HTTPS `VITE_API_BASE` |
| Missing `VITE_API_BASE` build | Failed as expected (exit 1) | Fail-closed enforced |
| Frontend `npm run lint` | Passed (0 errors, 32 warnings) | Existing codebase warnings |
| Frontend `npx vitest run` | 3 files / 37 tests passed | Includes API destination and CAPTCHA tests |
| Python `compileall` & `git diff --check` | Passed (exit 0) | Clean syntax and whitespace |
| Synthetic 900-event ML benchmark | Cold 33.41s, Warm 5.90s | CPU-only `torch 2.15.0+cpu`, `cuda: null`, `HF_HUB_OFFLINE=1`; exact forensic match (906 records, 1672 entities, 900 timeline events, 2 consistency, 905 ECVE, 0 candidates, 0 groups, 0 gaps) |
| Docker / live Azure / live Supabase | Not executed locally | Docker unavailable locally; awaiting CI and owner cloud rollout |

## Remaining Findings & Status

| Severity | Finding | Status |
| --- | --- | --- |
| Critical | Obsolete Vercel deployments may expose legacy API handlers with privileged credentials | Repo path removed; live immutable URL audit & retirement required (owner action) |
| High | Live Supabase CAPTCHA enforcement, private bucket policy, file-size cap, and disabled Data API | Repo code ready; live verification required (owner action) |
| High | Anonymous-to-permanent Auth deletion lacks an atomic provider API | Protected by `TRACEMIND_ALLOW_AUTH_USER_DELETION=false` interlock, `CONVERTED` state, and strict identity checks |
| Medium | Process-local HTTP per-minute rate limits (`rate_limit_service.py`) | Per-replica under multi-replica scaling; expensive analysis/report/upload limits are DB-backed |
| Medium | Docker image build, CI workflow, and live Azure revision rollout | Pending GitHub Actions execution & owner approval |
| Low | SQLite skips mid-transaction stage updates inside `analysis_orchestrator.py` | Safe on SQLite; PostgreSQL persists every stage update in an independent transaction |
| Low | Starlette deprecation warning on `HTTP_413_REQUEST_ENTITY_TOO_LARGE` | Cosmetic; 3 warnings in pytest |

## Schema & Migrations

Two new idempotent SQLAlchemy tables are created automatically by `Base.metadata.create_all`:
- `workspace_operations` (indexes `ix_workspace_ops_owner_expires`, `ix_workspace_ops_inv_expires`)
- `interactive_caches` (unique index `ix_interactive_cache_lookup` on `(owner_uid, investigation_id, cache_key)`)

Corresponding `CREATE INDEX IF NOT EXISTS` statements are registered in `get_postgres_migration_statements()` in `backend/app/database.py`. No existing columns are removed or altered destructively. Drain old API revisions before deploying the new worker protocol.

## Verdict

- **Controlled restricted evaluation (behind `/32` ingress guard + CI PostgreSQL test passing)**: **CONDITIONAL GO**
- **Unrestricted public evaluator access**: **NO-GO** until owner completes: (1) retiring obsolete Vercel API deployments & rotating any exposed credentials, (2) enabling Supabase Turnstile CAPTCHA and verifying bucket `file_size_limit` + private policy + disabled Data API, (3) passing CI (`hardening.yml` + Docker build + PostgreSQL coordination test), (4) verifying live Azure revision readiness and dry-run cleanup job, and (5) explicit owner approval to open ingress.
