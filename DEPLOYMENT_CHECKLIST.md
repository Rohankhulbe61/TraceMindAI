# TraceMind AI — Production Deployment Checklist

**Important**: Do not deploy, alter Azure networking, or modify production Supabase/Vercel variables directly from development workstations until every item below is verified by the project owner.

---

## 1. Pre-Merge Checks (`feature/demo-auth` -> `azure-test`)

- [ ] Backend unit & auth/isolation suite passes offline (`HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 python -m pytest -q`).
- [ ] Frontend build, lint, and Vitest pass (`npm run build && npm run lint && npx vitest run`).
- [ ] `git status` confirms zero `.env`, `.env.local`, service role keys, or temporary SQLite files are tracked.
- [ ] Review `.github/workflows/azure-deploy.yml` and `backend/Dockerfile.azure` (`--workers 1`).

---

## 2. Supabase Dashboard Hardening (Production Project)

- [ ] **Authentication -> Providers -> Anonymous Sign-Ins**: Enable **Allow anonymous sign-ins**.
- [ ] **Authentication -> Providers -> Email**: Ensure Email/Password is enabled; disable public self-registration (**Allow new users to sign up = OFF**) once the 4 team accounts exist, OR rely on `TRACEMIND_ALLOWED_USER_IDS`.
- [ ] **Authentication -> URL Configuration**:
  - **Site URL**: `https://tracemindai-cyan.vercel.app`
  - **Redirect URLs**: `https://tracemindai-cyan.vercel.app/reset-password`
- [ ] **Attack Protection**: Configure Cloudflare Turnstile CAPTCHA if public anonymous spam is observed.
- [ ] **Database Security (SQL Editor)**: Execute the RLS + `REVOKE ALL ON TABLE ... FROM anon, authenticated` script in [SECURITY_REVIEW.md](./SECURITY_REVIEW.md) so PostgREST Data API cannot expose backend tables.
- [ ] **Storage Security**: Confirm `tracemind-evidence` bucket has `public = false` and no permissive `anon`/`authenticated` `storage.objects` policies.

---

## 3. Azure Container Apps Environment Variables (`tracemind-api`)

Configure on `tracemind-api` (`Central India`) via Azure Portal / CLI (do **not** commit values):

### Required Core & Auth Variables
- `TRACEMIND_DB_URL` (existing Supabase PostgreSQL connection string)
- `SUPABASE_URL` (production Supabase project URL)
- `SUPABASE_PUBLISHABLE_KEY` (required if `HS256` `/auth/v1/user` fallback is used; asymmetric JWKS uses `SUPABASE_URL`)
- `SUPABASE_SERVICE_ROLE_KEY` (private Storage + optional `--delete-auth-users`)
- `SUPABASE_STORAGE_BUCKET=tracemind-evidence`
- `TRACEMIND_ALLOWED_USER_IDS=<uuid1>,<uuid2>,<uuid3>,<uuid4>`
- `TRACEMIND_CORS_ORIGINS=https://tracemindai-cyan.vercel.app`
- `TRACEMIND_FRONTEND_URL=https://tracemindai-cyan.vercel.app`
- `TRACEMIND_TRUST_PROXY_HEADERS=true` *(behind Azure Container Apps Envoy proxy)*
- `TRACEMIND_ADMIN_CLEANUP_KEY=<strong-random-secret>`

### Guest Controls & Protection Defaults
- `GUEST_MODE_ENABLED=true`
- `GUEST_ML_ENABLED=true`
- `GUEST_UPLOADS_ENABLED=true`
- `GUEST_REPORTS_ENABLED=true`
- `GLOBAL_MAX_CONCURRENT_ANALYSES=1`
- `GLOBAL_MAX_QUEUED_ANALYSES=5`
- `GLOBAL_GUEST_ANALYSES_PER_HOUR=40`
- `GLOBAL_GUEST_ANALYSES_PER_DAY=150`
- `GUEST_MAX_INVESTIGATIONS=5`
- `GUEST_MAX_FILES_PER_INVESTIGATION=20`
- `GUEST_MAX_FILE_SIZE_MB=10`
- `GUEST_MAX_TOTAL_STORAGE_MB=100`
- `GUEST_MAX_ANALYSES_PER_HOUR=10`
- `GUEST_MAX_ANALYSES_PER_DAY=25`
- `GUEST_MAX_CONCURRENT_ANALYSES=1`
- `GUEST_MAX_REPORTS_PER_HOUR=10`
- `GUEST_MAX_API_REQUESTS_PER_MINUTE=120`
- `GUEST_MAX_RECORDS_PER_ANALYSIS=5000`
- `GUEST_MAX_ARCHIVE_EXTRACTED_SIZE_MB=50`
- `GUEST_MAX_ARCHIVE_FILES=20`
- `GUEST_WORKSPACE_EXPIRY_HOURS=24`

---

## 4. Vercel Environment Variables (Frontend Project)

Set **only** browser-safe values in Vercel Project Settings:
- `VITE_API_BASE=https://tracemind-api.livelybush-9585181d.centralindia.azurecontainerapps.io`
- `VITE_SUPABASE_URL=https://YOUR_PROD_PROJECT_REF.supabase.co`
- `VITE_SUPABASE_PUBLISHABLE_KEY=YOUR_PROD_PUBLISHABLE_KEY`

*(If `vercel.json` `services.backend` remains active for preview branches, either mirror backend env vars on Vercel or remove the unused `services.backend` block if Vercel serves purely as a static SPA frontend pointing to `VITE_API_BASE`.)*

---

## 5. Controlled Azure Ingress Opening (Post-Auth Verification Only)

Currently `.github/workflows/azure-deploy.yml` protects `tracemind-api` with a `/32` IP restriction rule.
1. Deploy backend from `azure-test` with **all** auth, RLS, and quota environment variables active.
2. Verify `/api/health` returns `200`, while `GET /api/investigations` without a token returns `401`.
3. Only after verifying fail-closed auth and Supabase RLS, relax Azure Container Apps ingress restriction when opening evaluation access to external judges.
4. Monitor Azure Container Apps CPU/RAM/HTTP 429 metrics; if capacity pressure occurs, flip `GUEST_ML_ENABLED=false` or `GUEST_MODE_ENABLED=false` immediately without redeploying code.

---

## 6. Post-Deployment Verification & Scheduled Cleanup

1. Open `https://tracemindai-cyan.vercel.app/` -> verify landing page renders and network tab shows **zero** `/api/investigations` or `/api/dashboard` calls before sign-in.
2. Click **Continue as Guest** -> verify `POST /api/demo/load` + synthetic file upload + real ML analysis + PDF download succeed inside the temporary workspace.
3. Sign in as an approved investigator -> verify persistent workspace and absence of guest data.
4. Sign in with an unapproved test email (if testing) -> verify `403` and `/access-denied`.
5. Schedule periodic cleanup (`POST /api/admin/cleanup-guests?delete_auth_users=true` with `X-Admin-Cleanup-Key` via daily GitHub Actions cron or CLI `python -m scripts.cleanup_expired_guests --delete-auth-users`).
6. Legacy `local-default` preservation check: historical data remains inaccessible by default unless explicitly reassigned via `scripts/assign_legacy_workspace.py --target-uid <APPROVED_UID> --confirm`.

---

## 7. Emergency Rollback

- **Disable Guest ML only**: Set `GUEST_ML_ENABLED=false` on Azure Container Apps (keeps approved investigators online).
- **Disable all Guest access**: Set `GUEST_MODE_ENABLED=false`.
- **Restore IP restriction**: Re-apply owner `/32` ingress restriction in Azure Container Apps Networking.
- **Full Code Rollback**: Revert merge commit on `azure-test` / `main` and follow DDL rollback in [DATABASE_MIGRATION.md](./DATABASE_MIGRATION.md) if needed.
