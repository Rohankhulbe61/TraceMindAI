# TraceMind AI — Security Review

## 1. Authentication & Fail-Closed Design

- Every API router except `/api/health` requires a verified `Authorization: Bearer <access_token>` Supabase JWT via `get_current_user` (`backend/app/auth/supabase_auth.py`).
- `settings.is_auth_configured` requires `SUPABASE_URL`; missing auth configuration fails closed with `HTTP 503` (`AUTH_NOT_CONFIGURED`).
- JWT verification enforces signature (JWKS asymmetric keys with `PyJWKClient(..., cache_keys=False, lifespan=300)` or local `SUPABASE_JWT_SECRET` / `/auth/v1/user` fallback), `exp`, `aud="authenticated"`, `iss=<SUPABASE_URL>/auth/v1`, explicit `role="authenticated"`, and valid `sub`.
- The `/auth/v1/user` fallback also validates `aud`, `iss`, `exp`, and `sub` match on every request (including cache hits) and bounds `_USERINFO_CACHE` to 2,048 entries.
- Tokens claiming `sub="local-default"` or missing/empty `role` are rejected with `HTTP 401`.

## 2. Authorization, Isolation & Account Conversion Safety

- **Approved Investigators**: Non-anonymous users are permitted **only** when `uid` is listed in `TRACEMIND_ALLOWED_USER_IDS` or an active row in `workspace_members`. Self-signup and client-editable profile labels carry zero authorization authority.
- **Anonymous Guests**: Evaluated strictly from verified claims (`is_anonymous === true` or `app_metadata.provider === 'anonymous'`).
- **Converted Accounts**: When an approved non-anonymous user authenticates with a `uid` that has a `GuestWorkspace` record, status immediately transitions to `CONVERTED` and cleanup refuses to touch it.
- **Legacy Data**: `local-default` rows remain inaccessible to both guests and investigators.
- **Cross-User Isolation**: Every query filters by `owner_uid == current_user.uid` or calls `get_owned_investigation` / `get_owned_evidence`. `get_owned_evidence` also validates `assert_owned_object()` on durable cloud references.
- **Admin Cleanup**: `POST /api/admin/cleanup-guests` requires `X-Admin-Cleanup-Key` verified with `hmac.compare_digest` (returns `503` if unset, `403` on mismatch).

## 3. Transport, Browser, CORS & Response Security

- **Frontend-Only Vercel**: Root `vercel.json` excludes `/api` from SPA fallback and removes the legacy Python service.
- **API Destination Validation**: `frontend/src/api/destination.ts` requires an HTTPS origin in production, restricts authenticated requests to `/api/`, and uses `redirect: 'error'`.
- **Signed Uploads**: `uploadArchiveToSignedUrl` uses a separate `fetch` with `credentials: 'omit'`, `redirect: 'error'`, and zero bearer headers.
- **Security Headers Middleware** (`backend/app/main.py`): Sets `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`, and `Cache-Control: no-store` on `/api/*`.
- **CORS Safety**: `settings.cors_origin_list` strips wildcard `"*"` when `allow_credentials=True`.
- **Proxy Trust**: Uvicorn starts with `--no-proxy-headers`. `extract_client_ip` parses `X-Forwarded-For` from the trusted peer only when `TRACEMIND_TRUST_PROXY_HEADERS=true` and `TRACEMIND_TRUSTED_PROXY_CIDRS` explicitly lists trusted proxy networks.

## 4. Upload, Archive & Storage Security

- Direct multipart uploads enforce actual bytes read (not client `Content-Length`), per-file limits, total request cap (`TRACEMIND_MAX_REQUEST_MB`), magic-byte checks, extension/MIME checks, and rollback cleanup of created disk/cloud objects.
- Untrusted client-supplied `cloud_paths_json` is ignored during ingestion (`ingestion_service.py` / `evidence.py`).
- Signed Supabase archive upload sessions reserve the full `max_archive_compressed_bytes` against storage quota and retain the staging capability record through provider expiry (2h + 5m) so callers cannot bypass quotas or trigger premature deletion.
- ZIP archive handling blocks path traversal (`..`, absolute/drive paths, null bytes), symlinks/FIFOs/special entries, encrypted entries, nested archives (extension and raw `PK\x03\x04` inside non-DOCX), executable magic headers (`MZ`, `\x7fELF`, Mach-O), compression ratios >50x, and streamed byte overflows.
- `inspect_supabase_bucket()` verifies `public == false` and exposes `file_size_limit` so operators can confirm provider-side size enforcement.
- `DELETE /api/investigations/{id}` cleans up backing disk/cloud/report files and returns `409` if a live signed-upload capability exists for the investigation.

## 5. CAPTCHA & Signup Protection

- `@marsidev/react-turnstile` integrated into `LandingPage` (guest + password login), `ForgotPasswordPage` (password reset), and `GuestInitPage` (`/guest` when CAPTCHA is required/enabled and no existing anonymous session exists).
- Existing valid anonymous sessions restore seamlessly on refresh without prompting for a new CAPTCHA.
- Turnstile tokens are passed through official Supabase `options: { captchaToken }` calls; failed/expired/errored challenges clear tokens and reset the widget key.
- Production build fails closed if `VITE_CAPTCHA_REQUIRED=true` and `VITE_TURNSTILE_SITE_KEY` is empty.

## 6. Database & Storage Hardening (Owner Verification Checklist)

Because TraceMind connects directly via SQLAlchemy (`TRACEMIND_DB_URL`), keep Supabase Data API disabled or remove `public` from exposed schemas and verify RLS denies `anon`/`authenticated` PostgREST access across all tables — including the two newly added tables: `workspace_operations` and `interactive_caches`:

```sql
DO $$
DECLARE
  t TEXT;
BEGIN
  FOR t IN
    SELECT tablename FROM pg_tables
    WHERE schemaname = 'public'
      AND tablename IN (
        'user_profiles', 'investigations', 'evidence_files', 'evidence_records',
        'extracted_entities', 'timeline_events', 'consistency_findings',
        'ecve_findings', 'review_audit_logs', 'activity_events', 'notifications',
        'analysis_configs', 'entity_resolution_candidates',
        'evidence_provenance_events', 'finding_groups', 'evidence_gaps',
        'gap_resolution_history', 'investigation_narratives',
        'readiness_assessments', 'archive_staging_sessions', 'workspace_members',
        'guest_workspaces', 'quota_reservations', 'analysis_jobs',
        'cleanup_audit_logs', 'workspace_operations', 'interactive_caches'
      )
  LOOP
    EXECUTE format('ALTER TABLE public.%I ENABLE ROW LEVEL SECURITY;', t);
    EXECUTE format('REVOKE ALL ON TABLE public.%I FROM anon, authenticated;', t);
  END LOOP;
END $$;
```

Confirm Supabase Storage bucket `tracemind-evidence` is private (`public = false`), has no permissive `storage.objects` policies for `anon`/`authenticated`, and has a provider-side `file_size_limit` >= `50 MB`.

## 7. Remaining Risks

1. **Obsolete Vercel immutable deployments**: Repository route removed, but historical live URLs must be audited, protected, and retired with owner approval (and any exposed credentials rotated).
2. **Live Supabase/Azure verification**: CAPTCHA enforcement, bucket `file_size_limit`, Data API disabled state, and Docker startup have not yet been verified live.
3. **Process-local HTTP rate windows**: Exact at 1 replica / `--workers 1`; per-replica if scaled out (DB-backed quotas enforce ML/upload/report caps across replicas).
4. **No certified legal chain-of-custody**: UI notices explicitly state prototype status for authorized/synthetic test evidence only.
