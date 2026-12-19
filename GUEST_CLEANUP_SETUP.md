# Guest Cleanup Setup & Scheduled Job Guide

Guest expiry is denied immediately by server-side `GuestWorkspace` checks (`ACTIVE` + `expires_at > now`). Cleanup deletes workspace data idempotently while preserving quota history, protecting permanent accounts, and preventing races with active operations.

## 1. Safety & Lifecycle State Machine

`GuestWorkspace.status` transitions:
- `ACTIVE` -> `DELETING` -> `DELETED` (normal cleanup or user self-deletion)
- `ACTIVE` -> `EXPIRED` -> `DELETING` -> `DELETED` (expired cleanup)
- `ACTIVE` -> `CONVERTED` (permanent investigator authenticated with same `uid`; permanently protected from cleanup)
- On partial storage/disk failure during deletion, status returns to `EXPIRED` (keeping access denied) so the next cleanup run retries cleanly.

Protections enforced before any destructive step (`cleanup_service.py`):
- Acquires `analysis`, `ws:{uid}`, `storage`, and `reports` advisory guards.
- Refuses `LEGACY_LOCAL_UID`, `allowed_user_ids`, `workspace_members`, non-guest `UserProfile`, and `CONVERTED` workspaces.
- Skips workspaces with `RUNNING` `AnalysisJob` rows (`SKIPPED_ACTIVE_JOB`), active `WorkspaceOperation` leases (`SKIPPED_ACTIVE_OPERATION`), or unexpired Supabase signed upload capabilities (`SKIPPED_ACTIVE_JOB`).
- Validates durable object ownership (`assert_owned_object`) and filesystem ownership (`is_relative_to`) before every deletion.
- Cancels `QUEUED` jobs (`RELEASED`) and commits the `DELETING` tombstone before deleting cloud/disk objects.
- Preserves `QuotaReservation` rows (detaching `investigation_id`/`job_id`) through the 24-hour rolling window.

## 2. Anonymous Auth User Deletion Interlock

Supabase Auth Admin API has **no atomic delete-if-anonymous endpoint**. To eliminate accidental deletion of a recently converted permanent account:
- Automatic Supabase Auth user deletion is **disabled by default** (`TRACEMIND_ALLOW_AUTH_USER_DELETION=false`).
- Running `--delete-auth-users` without `TRACEMIND_ALLOW_AUTH_USER_DELETION=true` skips Auth deletion safely.
- When opted in (only during an approved window when anonymous-to-permanent conversion is disabled), cleanup re-fetches `/auth/v1/admin/users/{uid}` and verifies `is_anonymous === true`, empty `email`, empty `phone`, null `email_confirmed_at`/`phone_confirmed_at`, and no non-anonymous `identities`.
- Keep deleted `GuestWorkspace` tombstones (`status='DELETED'`) so old bearer tokens can never reopen a deleted workspace.

## 3. Running Cleanup Manually (CLI)

The cleanup script is bundled inside `backend/Dockerfile.azure` (`./scripts/cleanup_expired_guests.py`):

```bash
# Always dry-run first (simulates deletions, writes audit log, deletes nothing)
python -m scripts.cleanup_expired_guests --dry-run

# Delete expired guest workspace DB rows and durable storage (keeps Auth users)
python -m scripts.cleanup_expired_guests
```

A partial failure exits with status code `1` for alerting.

## 4. Replica-Local Temporary File Cleanup

A separate Azure Container Apps Job cannot access ephemeral files on other API replicas. Therefore, `local_file_cleanup_service.py` runs automatically every 10 minutes inside each API replica's `poll_queue` loop to prune:
- Expired local `archive_staging/` dirs not tied to active sessions/jobs/operations.
- Old generated PDFs in `reports_output/` exceeding `TRACEMIND_LOCAL_REPORT_TTL_SECONDS` (default 3600s).
- Ephemeral `originals/` and `working/` copies exceeding `TRACEMIND_LOCAL_EVIDENCE_CACHE_TTL_SECONDS` (default 3600s) **only** when a durable `cloud_storage_path` exists and no active job/operation references the investigation.
- Expired `workspace_operations` leases.

## 5. Proposed Azure Container Apps Job (Do Not Activate Without Approval)

> No live scheduled resource has been created or activated. Execute only after owner review, dry-run inspection, and Azure credit review.

```powershell
$group = 'rg-tracemind'
$environment = az containerapp show -g $group -n tracemind-api --query properties.managedEnvironmentId -o tsv
$image = 'tracemindregistry.azurecr.io/tracemind-backend@sha256:<APPROVED_DIGEST>'

# 1. Create Manual job first for dry-run verification (configure ACR pull identity and job-local secrets)
az containerapp job create `
  -g $group `
  -n tracemind-guest-cleanup `
  --environment $environment `
  --trigger-type Manual `
  --replica-timeout 1800 `
  --replica-retry-limit 1 `
  --replica-completion-count 1 `
  --parallelism 1 `
  --image $image `
  --cpu 0.5 `
  --memory 1Gi `
  --registry-server tracemindregistry.azurecr.io `
  --env-vars TRACEMIND_PRELOAD_MODELS=false TRACEMIND_ALLOW_AUTH_USER_DELETION=false SUPABASE_URL=<URL> SUPABASE_STORAGE_BUCKET=tracemind-evidence `
  --command python `
  --args -m scripts.cleanup_expired_guests --dry-run

# 2. Provision job-local secret references (not inherited from tracemind-api)
# az containerapp job secret set -g $group -n tracemind-guest-cleanup --secrets db-url='<SECRET>' supabase-key='<SECRET>'
# az containerapp job update -g $group -n tracemind-guest-cleanup --set-env-vars TRACEMIND_DB_URL=secretref:db-url SUPABASE_SERVICE_ROLE_KEY=secretref:supabase-key

# 3. Trigger manual dry-run and inspect executions
az containerapp job start -g $group -n tracemind-guest-cleanup
az containerapp job execution list -g $group -n tracemind-guest-cleanup -o table

# 4. After approving dry-run output, switch to hourly Schedule (UTC) without --dry-run
# az containerapp job update -g $group -n tracemind-guest-cleanup `
#   --trigger-type Schedule --cron-expression "0 * * * *" `
#   --command python --args -m scripts.cleanup_expired_guests
```

Reference: [Azure Container Apps Jobs](https://learn.microsoft.com/en-us/azure/container-apps/jobs)
