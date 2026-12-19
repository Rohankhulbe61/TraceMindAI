# Controlled Public Evaluator Rollout Checklist

**Current Verdict**:
- **Restricted evaluation (behind `/32` ingress guard + CI green)**: **CONDITIONAL GO**
- **Unrestricted public evaluator access**: **NO-GO** until all owner verification items below are completed.

## 1. Pre-Rollout Engineering & CI Gates
- [x] Interactive ML coordination and workspace-scoped caching implemented (`interactive_guard.py`)
- [x] Cleanup lifecycle fencing (`workspace_operations`), `DELETING`/`CONVERTED` states, and Auth deletion interlock implemented
- [x] Replica-local file cleanup implemented inside `poll_queue` (`local_file_cleanup_service.py`)
- [x] Persisted analysis stage progress and early `LeaseLostError` abort implemented
- [x] Investigation deletion cleans up disk files, PDFs, staging, and durable cloud objects
- [x] Security headers middleware and CORS wildcard stripping added
- [x] `GuestInitPage` CAPTCHA flow added and `captchaUtils.ts` extracted
- [x] Backend `pytest`: 68 passed, 1 skipped (PostgreSQL opt-in test skipped on Windows without local Postgres)
- [x] Frontend `build`, `lint` (0 errors, 32 warnings), `vitest` (3 files / 37 tests passed), and missing `VITE_API_BASE` fail-closed verified
- [x] Local synthetic 900-event ML benchmark matches historical Azure output counts identically (Cold 33.41s, Warm 5.90s, CPU-only `torch 2.15.0+cpu`)
- [ ] Run `.github/workflows/hardening.yml` on GitHub Actions (full ML + PostgreSQL 17 multi-process test + Docker build & startup assertions)

## 2. Supabase Configuration Steps (Owner Action)
1. **Authentication -> Providers -> Anonymous Sign-Ins**: Enable anonymous sign-ins for evaluator guest workspaces.
2. **Authentication -> Attack Protection / CAPTCHA**:
   - Create a Cloudflare Turnstile widget allowing Production domain (`tracemindai-cyan.vercel.app`) and approved Preview hostnames.
   - Select **Turnstile** in Supabase Auth CAPTCHA settings and paste the **Secret Key**.
   - Test missing, invalid, and expired CAPTCHA tokens against both anonymous login and password login/reset.
3. **Storage -> `tracemind-evidence`**:
   - Confirm **Public bucket = OFF** (`public = false`).
   - Confirm zero permissive `storage.objects` RLS policies for `anon` or `authenticated`.
   - Set provider-side **File size limit** (e.g., `50 MB` to match `max_archive_compressed_mb`).
4. **Settings -> API -> Data API**: Keep disabled (or remove `public` schema from exposed schemas) and apply the RLS/REVOKE SQL script from `SECURITY_REVIEW.md` (including `workspace_operations` and `interactive_caches`).

## 3. Vercel Frontend-Only Steps (Owner Action)
Follow `VERCEL_FRONTEND_ONLY_MIGRATION.md`:
- Configure `VITE_API_BASE`, `VITE_SUPABASE_URL`, `VITE_SUPABASE_PUBLISHABLE_KEY`, `VITE_CAPTCHA_REQUIRED=true`, and `VITE_TURNSTILE_SITE_KEY`.
- Remove all privileged backend env vars from Vercel.
- Verify zero Python functions appear in the Preview build output.
- Audit, protect, and retire obsolete immutable deployment URLs; rotate any exposed credentials.

## 4. Azure Container Apps Commands (Image-Preserving Updates & Verification)

Keep the existing `/32` ingress restriction enabled during restricted verification. Always pass `--image $image` explicitly when changing environment variables so the approved image digest is preserved.

```powershell
$group = 'rg-tracemind'
$app = 'tracemind-api'

# 1. Inspect current active/ready revisions, image, and traffic split
$image = az containerapp show -g $group -n $app --query 'properties.template.containers[0].image' -o tsv
Write-Output "Current image: $image"
az containerapp revision list -g $group -n $app --query '[].{name:name,active:properties.active,image:properties.template.containers[0].image,health:properties.healthState}' -o table
az containerapp show -g $group -n $app --query 'properties.{ready:latestReadyRevisionName,latest:latestRevisionName,traffic:configuration.ingress.traffic,ingress:configuration.ingress.ipSecurityRestrictions}' -o json

# 2. Example image-preserving emergency switch update (pause guest ML)
az containerapp update -g $group -n $app --image $image --set-env-vars GUEST_ML_ENABLED=false

# 3. Verify new revision is ready and carrying 100% traffic
az containerapp show -g $group -n $app --query 'properties.{ready:latestReadyRevisionName,latest:latestRevisionName,image:template.containers[0].image,traffic:configuration.ingress.traffic}' -o json

# 4. Rollback to a prior healthy revision (if needed)
# az containerapp ingress traffic set -g $group -n $app --revision-weight <PREVIOUS_REVISION>=100
```

## 5. Azure Credit Safeguards & Monitoring

- Start with **minReplicas=1, maxReplicas=1** only after reviewing Azure for Students credit burn (continuously running 1 replica supports the 5-second queue poll loop; scale-to-zero saves idle compute but pauses background pickup until woken by HTTP).
- Configure **Azure Cost Management budget alerts** (e.g., 50%, 75%, 90% of remaining credit). Quotas and replica limits do **not** guarantee a hard billing cap.
- Monitor: CPU/RAM usage, `429`/`503` rates, queued/running `analysis_jobs` depth and age, Supabase Auth anonymous signup rate, DB/Storage usage, `cleanup_audit_logs` failures, and Azure credit balance.

## 6. Post-Deployment End-to-End Smoke Test

Test with **2 isolated guests + 1 approved investigator**:
- Continue as Guest (CAPTCHA challenge), refresh page (session restored without new identity).
- Upload authorized evidence & run real ML analysis; inspect timeline, graph, consistency, verification, gaps, narrative, readiness, semantic/NL search, and PDF report download.
- Confirm Guest A cannot access Guest B, investigator data, or `local-default`.
- Confirm quotas, queued cancellation releasing quota, failed jobs remaining charged, emergency switches (`GUEST_ML_ENABLED=false` keeps read-only exploration working), and cleanup dry-run.
- Confirm `/api/auth/session` returns `401` unauthenticated.

Only after every box above passes and owner explicitly approves changing the `/32` ingress guard should public evaluator access be opened.

References: [Supabase CAPTCHA](https://supabase.com/docs/guides/auth/auth-captcha) · [Supabase Anonymous Users](https://supabase.com/docs/guides/auth/auth-anonymous) · [Azure Container Apps Environment Variables](https://learn.microsoft.com/en-us/azure/container-apps/environment-variables) · [Azure Container Apps Revisions](https://learn.microsoft.com/en-us/azure/container-apps/revisions)
