# TraceMind AI — Changelog (`feature/demo-auth`)

Summary of all changes implemented on branch `feature/demo-auth` (branched from `origin/azure-test`).

---

## 1. Dependencies Added

- **Frontend (`frontend/package.json`)**:
  - `@supabase/supabase-js`
- **Backend (`backend/requirements.txt`)**:
  - `PyJWT[crypto]>=2.8.0`
  - `httpx>=0.27.0`

---

## 2. Backend Files Created

- `backend/app/auth/supabase_auth.py` — Cryptographic Supabase JWT verification (JWKS `RS256`/`ES256`/`EdDSA`, `HS256` local secret or `/auth/v1/user` fallback), fail-closed config handling (`503`), anonymous claim detection, `TRACEMIND_ALLOWED_USER_IDS` & `workspace_members` authorization, and guest workspace lifecycle/expiration checks.
- `backend/app/services/rate_limit_service.py` — Sliding-window per-user and conservative per-IP API rate limiter (`Retry-After`, proxy header guard).
- `backend/app/services/quota_service.py` — Centralized backend-enforced guest & investigator limits, emergency feature flags, `QuotaReservation` ledger with PostgreSQL advisory lock coordination, and `get_usage_summary`.
- `backend/app/services/analysis_job_service.py` — Bounded ML analysis queue, investigator-first fair priority, duplicate & idempotency checks, stale heartbeat recovery, cancellation releasing quota, and synchronous wrapper for `/run`.
- `backend/app/services/cleanup_service.py` — Safe idempotent guest cleanup (`SKIPPED_ACTIVE_JOB` guard, permanent/`local-default` protection, Supabase Storage + local disk cleanup, optional anonymous auth deletion, `CleanupAuditLog`).
- `backend/app/api/auth.py` — `/api/auth/session`, `/api/auth/guest/acknowledge`, `/api/auth/guest/workspace`, `/api/usage`, and `/api/admin/cleanup-guests`.
- `backend/scripts/__init__.py`
- `backend/scripts/cleanup_expired_guests.py` — Standalone CLI (`--dry-run`, `--delete-auth-users`).
- `backend/scripts/assign_legacy_workspace.py` — Admin CLI to inspect (`--list`) or reassign `local-default` data (`--target-uid ... --confirm`).
- `backend/tests/test_auth_guest_isolation.py` — Automated regression tests covering auth, cross-user & `local-default` isolation, guest live E2E pipeline, quotas/atomic reservations/emergency flags, queue recovery, and cleanup idempotency.

---

## 3. Backend Files Modified

- `backend/requirements.txt` & `backend/.env.example`
- `backend/app/config.py` — Supabase auth settings, `TRACEMIND_ALLOWED_USER_IDS`, emergency switches, guest/investigator limits, and global Azure safeguards via `AliasChoices`.
- `backend/app/models/entities.py` — Added `account_type` on `UserProfile` plus `WorkspaceMember`, `GuestWorkspace`, `QuotaReservation`, `AnalysisJob`, `CleanupAuditLog`.
- `backend/app/database.py` — Idempotent SQLite & PostgreSQL migrations (`Base.metadata.create_all` + additive columns/indexes).
- `backend/app/auth/local_workspace.py` — Replaced runtime `local-default` user with exports from `supabase_auth.py`.
- `backend/app/auth/ownership.py` — Converted `ensure_vercel_demo_if_empty` into a safe no-op; preserved strict ownership helpers.
- `backend/app/utils/security.py` — Removed unused `verify_local_access`.
- `backend/app/schemas/schemas.py` — Added auth session, usage summary, and analysis job schemas; updated `UserProfileResponse`.
- `backend/app/services/storage_service.py` — Scoped object keys by `sanitize_owner_segment(owner_uid)`.
- `backend/app/services/ingestion_service.py` — Per-tier file size caps and owner-scoped disk/object paths.
- `backend/app/services/archive_service.py` — Per-tier archive count/size caps and owner-scoped object keys.
- `backend/app/services/report_service.py` — Owner-scoped report object keys.
- `backend/app/services/demo_service.py` — Workspace-scoped deterministic `DEMO-*` IDs (`owner_uid:target_id`) and quota checks.
- `backend/app/api/main.py` -> Registered `auth.router`.
- `backend/app/api/system.py` — Kept `/api/health` minimal/public; preserved strict `owner_uid` dashboard filtering.
- `backend/app/api/investigations.py` — Enforced guest investigation creation quota.
- `backend/app/api/evidence.py` — Enforced upload/archive/demo quotas and guest feature switches.
- `backend/app/api/analysis.py` — Added `/jobs`, `/jobs/active`, `/jobs/{job_id}`, `/jobs/{job_id}/cancel` and updated `/run` to use bounded queue & quota ledger.
- `backend/app/api/reports.py` — Enforced report generation limits and emergency flags.
- `backend/app/api/intelligence.py` — Replaced hardcoded `"Lead Investigator"` actor with verified user identity helper.
- `backend/tests/conftest.py`, `test_tracemind_api.py`, `test_production_persistence.py`, `test_archive_import.py`, `test_tm_2026_014_audit.py` — Updated to supply valid signed test JWTs and verify isolated workspaces.

---

## 4. Frontend Files Created

- `frontend/src/lib/supabase.ts` — Singleton browser Supabase Auth client.
- `frontend/src/context/AuthContext.tsx` — Session persistence, anonymous guest reuse/init, password recovery, logout cleanup, and reactive usage refresh.
- `frontend/src/components/auth/ForensicEntryVisual.tsx` — Interactive SVG evidence correlation preview & ChronoTrace mini-timeline for the public landing page.
- `frontend/src/pages/LandingPage.tsx` — Split glassmorphism public entry & investigator sign-in experience (`/` and `/login`).
- `frontend/src/pages/AuthFlowPages.tsx` — `/guest`, `/forgot-password`, `/reset-password`, and `/access-denied`.
- `frontend/src/components/guest/GuestUsagePanel.tsx` — Compact real-data quota progress bars & remaining workspace lifetime.
- `frontend/src/components/guest/QuotaLimitModal.tsx` — Explanatory modal at 100% exhaustion with backend reset countdown.
- `frontend/src/components/guest/GuestPrivacyModal.tsx` — First-upload guest processing notice & acknowledgement modal.
- `frontend/src/components/AnalysisQueueBanner.tsx` — Live queued/running job progress, queue position, and cancel button.
- `frontend/src/test/AuthAndGuest.test.tsx` — Automated Vitest suite for public gating, auth flows, guest onboarding, usage panel, privacy modal, and quota modal.

---

## 5. Frontend Files Modified

- `frontend/package.json`, `frontend/package-lock.json`, `frontend/.env.example`
- `frontend/src/types/api.ts` — Auth session, usage summary, and analysis job interfaces.
- `frontend/src/services/sessionEvidenceCache.ts` — Added `clearAllSessionEvidenceCache()`.
- `frontend/src/api/client.ts` — `buildApiUrl` trailing-slash normalization, `ApiError`, conditional bearer injection (never attached to third-party/signed URLs), single-flight 401 refresh, centralized error hooks, and auth/usage/job API methods.
- `frontend/src/context/WorkspaceContext.tsx` — Authenticated-only fetching, private state/cache wipe on logout/user switch, 80% quota advisory toast, shared queued ML job polling.
- `frontend/src/App.tsx` — Public/protected routing (`/` landing vs `/dashboard`), `<AuthProvider>`, `<QuotaLimitModal>`.
- `frontend/src/components/Layout.tsx` — Header Guest Workspace badge, compact `GuestUsagePanel` inside profile popover, role-aware logout/switch actions, `<AnalysisQueueBanner />`.
- `frontend/src/pages/EvidenceRepositoryPage.tsx` — Pre-upload `GuestPrivacyModal` gate for unacknowledged guests.
- `frontend/src/pages/SettingsPage.tsx` — Investigator profile & password change; Guest workspace lifetime, usage bars, End Guest Session, and Delete My Guest Workspace confirmation.
- `frontend/src/test/App.test.tsx` — Updated test wrapper for authenticated workspace context and mock API client methods.

---

## 6. Documentation Files Added

- `AUTHENTICATION_SETUP.md`
- `GUEST_MODE.md`
- `RESOURCE_PROTECTION.md`
- `SECURITY_REVIEW.md`
- `DATABASE_MIGRATION.md`
- `DEPLOYMENT_CHECKLIST.md`
- `CHANGELOG_DEMO_AUTH.md`
