# Production Hardening Changelog

Branch: `feature/production-hardening` (based on `origin/azure-test` at `5eb8c35`). All changes remain local and uncommitted. No pushes, merges, live cloud edits, credential rotations, or paid resources were created.

## Summary of Changes (Cumulative)

### Added
- `backend/app/services/interactive_guard.py`: PostgreSQL advisory try-lock interactive ML slot + workspace-scoped `interactive_caches` helpers and invalidation.
- `backend/app/services/local_file_cleanup_service.py`: Safe replica-local sweep for expired `archive_staging/`, old `reports_output/*.pdf`, expired `workspace_operations` leases, and cloud-backed cached `originals/`/`working/` copies.
- `frontend/src/api/destination.ts`: Strict HTTPS API origin & path validation.
- `frontend/src/components/auth/Captcha.tsx` & `captchaUtils.ts`: Turnstile widget and build/runtime validation helpers split for clean Fast Refresh.
- `.github/workflows/hardening.yml`: Full backend + frontend + PostgreSQL 17 CI workflow.
- `backend/tests/test_hardening.py` & `backend/tests/test_postgres_coordination.py`: Regression & PostgreSQL multi-process coordination tests.
- `frontend/src/test/Hardening.test.ts`: API destination and CAPTCHA tests.
- Documentation deliverables: `PRODUCTION_HARDENING.md`, `VERCEL_FRONTEND_ONLY_MIGRATION.md`, `RESOURCE_PROTECTION.md`, `GUEST_CLEANUP_SETUP.md`, `SECURITY_REVIEW.md`, `PUBLIC_ACCESS_CHECKLIST.md`, `CHANGELOG_PRODUCTION_HARDENING.md`.

### Changed
- **Models & DB** (`backend/app/models/entities.py`, `backend/app/database.py`): Added `WorkspaceOperation` (`workspace_operations`) and `InteractiveCache` (`interactive_caches`) tables and PostgreSQL index statements.
- **Configuration** (`backend/app/config.py`, `backend/.env.example`): Added `TRACEMIND_ANALYSIS_ACCEPTING_JOBS`, `TRACEMIND_TRUSTED_PROXY_CIDRS`, `TRACEMIND_GLOBAL_GUEST_STORAGE_MB` (1024), `TRACEMIND_GLOBAL_GUEST_UPLOADS_PER_HOUR` (200), `TRACEMIND_GLOBAL_GUEST_REPORTS_PER_HOUR` (50), `TRACEMIND_MAX_REQUEST_MB` (105), `TRACEMIND_ALLOW_AUTH_USER_DELETION` (false), `TRACEMIND_WORKSPACE_OPERATION_TTL_SECONDS` (300), `TRACEMIND_INTERACTIVE_CACHE_TTL_SECONDS` (1800), `TRACEMIND_LOCAL_REPORT_TTL_SECONDS` (3600), `TRACEMIND_LOCAL_EVIDENCE_CACHE_TTL_SECONDS` (3600). Stripped wildcard `*` from `cors_origin_list`.
- **Auth** (`backend/app/auth/supabase_auth.py`, `backend/app/auth/ownership.py`): Required `SUPABASE_URL`, enforced explicit `role="authenticated"` (including `/auth/v1/user`), bounded `_USERINFO_CACHE`, transitioned non-anonymous logins matching an existing `GuestWorkspace` to `CONVERTED`, rejected `DELETING`/`CONVERTED` on guest path, validated durable object ownership.
- **Interactive ML Endpoints** (`backend/app/api/timeline.py`, `backend/app/api/intelligence.py`, `backend/app/api/analysis.py`, `backend/app/api/verification.py`, `backend/app/services/timeline_service.py`): Added caching, `interactive_ml` coordination, `max_length=256` on search queries, graceful timeline degradation, once-per-version gap auto-detection, persisted readiness reads with invalidation on review/evidence/analysis changes, and `GUEST_ML_ENABLED` + active-job checks on mutation endpoints (`refresh`/`regenerate`).
- **Quotas & Cleanup** (`backend/app/services/quota_service.py`, `backend/app/services/cleanup_service.py`, `backend/app/api/auth.py`, `backend/app/services/archive_service.py`, `backend/app/services/storage_service.py`): Added `workspace_operation()` lease manager with clean error handling; moved `UPLOAD` reservation after storage limit checks and skipped double-charge on `replacing_stage`; preserved `QuotaReservation` history on deletion; added `DELETING` and `CONVERTED` checks, `WorkspaceOperation` fencing, strict anonymous identity checks + `allow_auth_user_deletion` interlock, owner-prefix check in `cleanup_expired_staging_sessions`, and `file_size_limit` inspection in `inspect_supabase_bucket`.
- **Evidence, Investigations, Reports & Demo** (`backend/app/api/evidence.py`, `backend/app/api/investigations.py`, `backend/app/api/reports.py`, `backend/app/api/system.py`, `backend/app/services/demo_service.py`, `backend/app/services/ingestion_service.py`, `backend/app/services/report_service.py`): Wrapped mutations in `workspace_operation`, cleaned up disk/cloud/report files on `DELETE /api/investigations/{id}` (and blocked 409 on live signed capabilities), cleaned up orphaned files on upload/demo rollback, dropped untrusted `cloud_paths_json`, removed global `reports` advisory lock hold during PDF rendering, added cache invalidation, and microsecond-precision report filenames.
- **Analysis Jobs & Orchestrator** (`backend/app/services/analysis_job_service.py`, `backend/app/services/analysis_orchestrator.py`): DB-backed admission/claims with PostgreSQL advisory locks, 5-second queue poll + 10-minute replica-local sweep, independent heartbeats, `with_for_update(skip_locked=True)` stale recovery on PostgreSQL, persisted stage progress, `LeaseLostError` early abort, cache invalidation on commit, investigator priority with 5-minute guest aging.
- **Main App & Infrastructure** (`backend/app/main.py`, `backend/Dockerfile.azure`, `.github/workflows/azure-deploy.yml`, `vercel.json`): Added security headers middleware, background queue dispatcher lifespan, cleanup CLI in Docker image, `--no-proxy-headers`, CI startup assertions, frontend-only Vercel config.
- **Frontend** (`frontend/package.json`, `frontend/package-lock.json`, `frontend/.env.example`, `frontend/vite.config.ts`, `frontend/tsconfig.node.json`, `frontend/src/api/client.ts`, `frontend/src/context/AuthContext.tsx`, `frontend/src/pages/LandingPage.tsx`, `frontend/src/pages/AuthFlowPages.tsx`): Added `@marsidev/react-turnstile ^1.7.0`, build-time `VITE_API_BASE` and CAPTCHA validation, `redirect: 'error'` and credential-free signed uploads, `GuestInitPage` CAPTCHA flow, fixed stale closure error reporting in `signInWithPassword`.
- **Tests** (`backend/tests/test_archive_import.py`, `backend/tests/test_hardening.py`, `frontend/src/test/AuthAndGuest.test.tsx`, `frontend/src/test/Hardening.test.ts`): Updated signed capability retention assertions, scoped commit-outage test in `test_archive_import.py`, added tests for active-op cleanup fencing, converted account protection, auth-user deletion interlock, interactive ML caching & read-only access after quota/ML pause, replica-local file cleanup, security headers & CORS wildcard stripping, `analysis_accepting_jobs` switch, failed upload quota non-leakage, investigation delete file cleanup, early `LeaseLostError` abort, and CAPTCHA utility checks.

## Verification Results (This Session)

- **Backend `pytest`**: 68 passed, 1 skipped (3 failures found on first run were fixed and re-verified: `3 passed in 30.69s`; `test_postgres_coordination.py` skipped locally because PostgreSQL is not installed on this Windows host; prior run on PostgreSQL 17 passed 3-process claim exclusion). 3 Starlette `HTTP_413_REQUEST_ENTITY_TOO_LARGE` deprecation warnings.
- **Frontend `npm.cmd run build`**: Passed (`3.58s`) with placeholder HTTPS `VITE_API_BASE`.
- **Missing `VITE_API_BASE` production build**: Failed as expected (`exit 1`).
- **Frontend `npm.cmd run lint`**: Passed (`0 errors`, `32 warnings`).
- **Frontend `npx.cmd vitest run`**: 3 files / 37 tests passed.
- **Python `compileall` & `git diff --check`**: Passed (`exit 0`).
- **Local ML Benchmark** (`TraceMind_Synthetic_Forensic_Test_Dataset.txt`, `173.7 KB`, CPU-only `torch 2.15.0+cpu`, `cuda: null`, `HF_HUB_OFFLINE=1`):
  - Cold run: `33.41s`
  - Warm run: `5.90s`
  - Exact forensic match (cold & warm): `906` records, `1672` entities, `900` timeline events, `2` consistency findings, `905` ECVE findings, `0` entity candidates, `0` finding groups, `0` evidence gaps.
- **Docker / live Azure / live Supabase**: Not run locally (Docker unavailable; no live cloud edits allowed).
