# TraceMind AI — Security Review

## 1. Authentication & Fail-Closed Design

- **Previous State (Removed)**: Protected endpoints resolved `current_user` to a shared `"local-default"` workspace (`backend/app/auth/local_workspace.py`).
- **Current State**:
  - `backend/app/auth/local_workspace.py` re-exports `get_current_user` from `backend/app/auth/supabase_auth.py`.
  - Every API router except `/api/health` requires a verified `Authorization: Bearer <access_token>` Supabase JWT.
  - Token verification validates signature (JWKS asymmetric keys or server-configured `SUPABASE_JWT_SECRET` / `/auth/v1/user`), `exp`, `aud="authenticated"`, `iss`, `role="authenticated"`, and `sub`.
  - Missing server auth config fails closed with `HTTP 503` (`AUTH_NOT_CONFIGURED`).
  - Tokens claiming `sub="local-default"` are explicitly rejected (`HTTP 401`).

---

## 2. Authorization & Privilege Separation

- **Approved Investigators**: Non-anonymous Supabase accounts are permitted **only** if `uid` appears in `TRACEMIND_ALLOWED_USER_IDS` or an active row in `workspace_members`. Self-signup or client-editable profile `role` strings (`SettingsPage` "Display Role Label") carry zero authorization authority on the backend.
- **Anonymous Guests**: Evaluated strictly from verified Supabase JWT claims (`is_anonymous === true` or `app_metadata.provider === 'anonymous'`).
- **Protected Admin Endpoint**: `POST /api/admin/cleanup-guests` requires `X-Admin-Cleanup-Key` compared via `hmac.compare_digest` against `TRACEMIND_ADMIN_CLEANUP_KEY` (returns `503` if unconfigured, `403` on mismatch).

---

## 3. User & Workspace Data Isolation

All workspace queries filter on `owner_uid == current_user.uid` (`WorkspaceUser.uid`) or pass through `get_owned_investigation` / `get_owned_evidence` (`backend/app/auth/ownership.py`):
- **Investigations & Demo Loads**: `Investigation.owner_uid == current_user.uid`. Demo IDs use `deterministic_id_scope(f"{owner_uid}:{target_id}")`.
- **Evidence, Integrity, Preview & Downloads**: `get_owned_evidence(db, evidence_id, current_user.uid)` verifies ownership before reading local disk or fetching signed/private Supabase Storage objects.
- **Archives**: `ArchiveStagingSession.owner_uid` verified on scan/commit/staging cleanup; zip-slip (`resolve_safe_path`), symlink rejection, nested archive blocking, compression ratio limits, and magic-header checks remain active.
- **Analysis, Search, Timeline, Consistency, ECVE, Verification, Gaps, Narrative, Readiness, Reports**: Verified by investigation ownership; dashboard and search queries filter strictly by `current_user.uid`.
- **Background Jobs**: `GET /api/analysis/jobs/{job_id}` and `POST /api/analysis/jobs/{job_id}/cancel` filter by `AnalysisJob.owner_uid == current_user.uid`.
- **Frontend State Clearing**: `AuthContext.signOut` and identity change detection clear `clearAllSessionEvidenceCache()`, remove `tracemind_active_inv:*` keys from `localStorage`, and reset workspace state.

---

## 4. Alternate API Route Audit (`vercel.json`)

- `vercel.json` defines `services.backend` (`entrypoint: "app.main:app"`) for `/api/(.*)` alongside the Azure Container Apps backend (`VITE_API_BASE`).
- Because `backend/app/main.py` itself enforces `get_current_user` (and fails closed with `503` if `SUPABASE_URL` / auth config is absent), accessing `/api/*` via the Vercel deployment cannot bypass authentication or expose `local-default` investigations.
- However, if Vercel's hosted `/api/*` service is enabled alongside Azure, `SUPABASE_URL`, `SUPABASE_PUBLISHABLE_KEY`, `TRACEMIND_ALLOWED_USER_IDS`, `SUPABASE_SERVICE_ROLE_KEY`, and `TRACEMIND_DB_URL` must match Azure (or remove the unused `services.backend` route on Vercel so all API requests terminate solely at Azure).

---

## 5. Supabase Database Security (PostgREST / RLS Recommendations)

Because TraceMind AI connects directly from FastAPI using SQLAlchemy (`TRACEMIND_DB_URL`) rather than querying tables from the browser via Supabase JS Data API, direct anonymous/authenticated browser queries against application tables via PostgREST (`https://<ref>.supabase.co/rest/v1/*`) must be blocked.

**Do NOT apply to production before reviewing; execute these SQL hardening commands in Supabase SQL Editor when ready:**

```sql
-- 1. Enable Row Level Security on all TraceMind tables so PostgREST denies by default
DO $$
DECLARE
  t TEXT;
BEGIN
  FOR t IN
    SELECT tablename FROM pg_tables
    WHERE schemaname = 'public'
      AND tablename IN (
        'user_profiles', 'investigations', 'evidence_files', 'evidence_records',
        'extracted_entities', 'entity_relations', 'timeline_events',
        'consistency_findings', 'ecve_findings', 'verification_decisions',
        'entity_resolution_candidates', 'finding_groups', 'evidence_gaps',
        'gap_resolution_history', 'investigation_narratives',
        'readiness_assessments', 'report_export_logs', 'activity_events',
        'notifications', 'archive_staging_sessions', 'workspace_members',
        'guest_workspaces', 'quota_reservations', 'analysis_jobs',
        'cleanup_audit_logs'
      )
  LOOP
    EXECUTE format('ALTER TABLE public.%I ENABLE ROW LEVEL SECURITY;', t);
    EXECUTE format('REVOKE ALL ON TABLE public.%I FROM anon, authenticated;', t);
  END LOOP;
END $$;
```

*Note*: The `postgres` / SQLAlchemy backend owner role retains access while anonymous Supabase Auth sessions and `anon` Data API keys cannot read/write any table directly via `/rest/v1/*`. Additionally, consider removing `public` from **Exposed schemas** in **Supabase Dashboard -> Settings -> API -> Data API**.

---

## 6. Supabase Storage Security

- Bucket `tracemind-evidence` is verified private (`public = false`) by `_ensure_supabase_private_bucket()` (`backend/app/services/storage_service.py`).
- All evidence, working copies, staging archives, and reports are scoped under `<kind>/<owner_uid>/<investigation_id>/...` (and `reports/<investigation_id>/<owner_uid>/...`) using `sanitize_owner_segment(owner_uid)`.
- All uploads and downloads are brokered by FastAPI using `SUPABASE_SERVICE_ROLE_KEY`; frontend clients never receive `SUPABASE_SERVICE_ROLE_KEY` or bucket-wide credentials, and `api/client.ts` never attaches Supabase Auth bearer tokens to third-party signed URLs.
- Ensure no permissive Storage RLS policies allow `authenticated` or `anon` roles direct `SELECT`/`INSERT` on `storage.objects` for `bucket_id = 'tracemind-evidence'`.

---

## 7. Remaining Risks & Mitigations

1. **Azure Container Apps IP Restrictions**: Existing `.github/workflows/azure-deploy.yml` enforces a `/32` IP restriction on `tracemind-api`. Keep IP restrictions enabled until Supabase Data API RLS/revocations, `SUPABASE_*` secrets, `TRACEMIND_ALLOWED_USER_IDS`, and Cloudflare Turnstile (if needed) are configured in production.
2. **Process-Local API Rate Limiting**: If Azure Container Apps is scaled beyond 1 replica, `rate_limit_service.py` applies per-replica limits rather than shared limits (ML/Report quotas are cross-replica via PostgreSQL).
3. **Anonymous Account Accumulation in Supabase Auth**: Expired guest DB/storage rows are cleaned by `cleanup_expired_guests.py`; passing `--delete-auth-users` removes expired anonymous identities from `auth.users` using `SUPABASE_SERVICE_ROLE_KEY` (only after verifying `is_anonymous === true`).
4. **No Judicial Chain-of-Custody**: UI notices (`GuestPrivacyModal` and `LandingPage`) explicitly state TraceMind AI is a research prototype for synthetic/authorized test evidence only.
