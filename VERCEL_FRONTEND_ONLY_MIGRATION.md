# Frontend-Only Vercel Migration

The previous multi-service `vercel.json` deployed both a Python FastAPI service and the React frontend. The hardened configuration deploys **static frontend assets only** from Vercel, routes all authenticated API traffic directly to Azure Container Apps, and retains Supabase for PostgreSQL, Auth, and private evidence storage.

## 1. Vercel Dashboard Settings

1. Record the current Production deployment URL, commit SHA, custom domain aliases, and active Preview deployments.
2. Keep **Root Directory** at the repository root (`.`).
3. Set **Framework Preset** to `Other`.
4. Confirm build overrides match `vercel.json`:
   - Install Command: `npm ci --prefix frontend`
   - Build Command: `npm run build --prefix frontend`
   - Output Directory: `frontend/dist`
5. Confirm the SPA rewrite excludes `/api`: `source: "/((?!api(?:/|$)).*)"` -> `destination: "/index.html"`.
6. After deploying a protected Preview, inspect the Vercel **Functions / Outputs** tab and confirm **zero Python serverless functions** exist.

## 2. Complete Frontend Environment Variable Inventory

Configure these independently for **Production** and approved **Preview** environments:

| Variable | Required | Example / Value | Notes |
| --- | --- | --- | --- |
| `VITE_API_BASE` | Yes (fails build if missing/invalid) | `https://tracemind-api.livelybush-9585181d.centralindia.azurecontainerapps.io` | Must be HTTPS origin only (no trailing path or credentials) |
| `VITE_SUPABASE_URL` | Yes | `https://<project-ref>.supabase.co` | Public project URL |
| `VITE_SUPABASE_PUBLISHABLE_KEY` | Yes | `<publishable/anon key>` | Browser-safe key only |
| `VITE_CAPTCHA_REQUIRED` | Yes for public mode | `true` (public) / `false` (local dev) | Build fails if `true` without site key |
| `VITE_TURNSTILE_SITE_KEY` | Yes when CAPTCHA enabled | `<cloudflare-turnstile-site-key>` | Public widget key only |

### Variables to Remove from Vercel
Remove all backend/privileged secrets from Vercel project settings (they belong exclusively in Azure Container Apps secrets/env):
- `DATABASE_URL`, `POSTGRES_URL`, `POSTGRES_PRISMA_URL`, `TRACEMIND_DB_URL`
- `SUPABASE_SERVICE_ROLE_KEY`, `TRACEMIND_SUPABASE_SERVICE_ROLE_KEY`
- `SUPABASE_JWT_SECRET`, `TRACEMIND_SUPABASE_JWT_SECRET`
- `BLOB_READ_WRITE_TOKEN`, `TRACEMIND_BLOB_READ_WRITE_TOKEN`
- `ADMIN_CLEANUP_KEY`, `TRACEMIND_ADMIN_CLEANUP_KEY`
- Backend quota/feature flags (`GUEST_*`, `GLOBAL_*`, `TRACEMIND_*`)

## 3. Runtime Safety Guarantees

- Missing or non-HTTPS `VITE_API_BASE` fails `vite build` immediately.
- Local Vite development supports blank `VITE_API_BASE` and proxies `/api` to `http://127.0.0.1:8000`.
- `destination.ts` restricts all authenticated API calls to the configured origin and `/api/` paths.
- Authenticated fetches use `redirect: 'error'`.
- Signed Supabase uploads use a separate fetch with `credentials: 'omit'`, `redirect: 'error'`, and no `Authorization` header.

## 4. Old Deployment Protection, Retirement & Credential Rotation

Environment variable updates only affect **future** deployments. Older immutable deployment URLs (`*.vercel.app`) may still serve the legacy Python API with previously bound credentials.

1. List all existing Vercel deployments and aliases in the Vercel dashboard (or `vercel ls`).
2. Test `/api/health`, `/api/auth/session`, `/api/investigations`, and `/api/evidence` anonymously against each historical immutable URL in an incognito browser.
3. Enable **Vercel Deployment Protection** (Vercel Authentication / Password Protection) on Preview and legacy deployments while preparing replacement.
4. Keep the current working Production deployment online until the frontend-only replacement passes smoke checks.
5. **Owner approval required** before deleting obsolete deployments or rotating credentials:
   - If any obsolete deployment exposed a working API handler or leaked credentials, rotate:
     - **Supabase database password** (update Azure `TRACEMIND_DB_URL` secret).
     - **Supabase `service_role` / secret API key** (update Azure `SUPABASE_SERVICE_ROLE_KEY` secret and cleanup job secret).
     - **Supabase JWT signing secret** (only if compromised; plan session invalidation).
     - **`TRACEMIND_ADMIN_CLEANUP_KEY`** (generate new random 32+ byte secret).
     - **`BLOB_READ_WRITE_TOKEN`** (if Vercel Blob was ever provisioned; revoke if unused).
   - After rotation, update Azure Container Apps secrets with explicit `--image <current-approved-image>`, verify the new ready revision, and confirm old URLs no longer serve API responses.
6. Rollback targets a previously verified frontend-only Vercel deployment.

References: [Vercel Vite docs](https://vercel.com/docs/frameworks/frontend/vite) · [Vercel Deployment Protection](https://vercel.com/docs/deployment-protection)
