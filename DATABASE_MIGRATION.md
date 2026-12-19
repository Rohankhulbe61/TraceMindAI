# TraceMind AI — Database Migration & Cleanup Guide

## 1. Schema Changes Overview

All schema updates (`backend/app/models/entities.py` and `backend/app/database.py`) are **strictly additive and non-destructive**. Existing `local-default` investigations, findings, and user records are preserved untouched.

### Modified Tables
1. `user_profiles`:
   - Added `account_type VARCHAR(32) NOT NULL DEFAULT 'investigator'`

### New Tables
1. `workspace_members`: Approved permanent investigator allowlist (`uid`, `email`, `display_name`, `member_role`, `is_active`, `approved_by`, timestamps).
2. `guest_workspaces`: Guest lifecycle and privacy tracking (`uid`, `status`, `privacy_acknowledged`, `privacy_acknowledged_at`, `created_at`, `expires_at`, `last_activity_at`, `deleted_at`).
3. `quota_reservations`: Atomic per-user and global quota ledger (`id`, `owner_uid`, `account_type`, `resource_type`, `investigation_id`, `job_id`, `status`, `created_at`, `updated_at`) with composite indexes `ix_quota_res_owner_res_created` and `ix_quota_res_type_res_created`.
4. `analysis_jobs`: Bounded ML job queue & status tracking (`id`, `investigation_id`, `owner_uid`, `account_type`, `status`, `stage`, `idempotency_key`, `params_json`, `result_json`, `error_message`, `created_at`, `started_at`, `heartbeat_at`, `completed_at`) with indexes `ix_analysis_jobs_inv_status` and `ix_analysis_jobs_owner_status`.
5. `cleanup_audit_logs`: Audit log for dry-run, user-initiated, and scheduled guest cleanups (`id`, `target_uid`, `action`, `dry_run`, `status`, `items_removed_json`, `error_message`, `created_at`).

---

## 2. Automatic Startup Migration (`ensure_runtime_initialized`)

Both SQLite (local dev) and PostgreSQL (Supabase) run `Base.metadata.create_all` followed by `ensure_schema_migrations()` on application startup (`backend/app/database.py`).

### PostgreSQL Reference SQL (`get_postgres_migration_statements()`)

If deploying manually or reviewing DDL changes prior to app rollout:

```sql
-- New tables are created by SQLAlchemy Base.metadata.create_all on startup.
-- Additive column & index statements:
ALTER TABLE user_profiles ADD COLUMN IF NOT EXISTS account_type VARCHAR(32) NOT NULL DEFAULT 'investigator';
CREATE INDEX IF NOT EXISTS ix_quota_res_owner_res_created ON quota_reservations (owner_uid, resource_type, created_at);
CREATE INDEX IF NOT EXISTS ix_quota_res_type_res_created ON quota_reservations (account_type, resource_type, created_at);
CREATE INDEX IF NOT EXISTS ix_analysis_jobs_inv_status ON analysis_jobs (investigation_id, status);
CREATE INDEX IF NOT EXISTS ix_analysis_jobs_owner_status ON analysis_jobs (owner_uid, status);
```

*(Along with existing idempotent `IF NOT EXISTS` column/index guards from earlier releases.)*

---

## 3. Rollback Instructions

If you need to revert schema additions after rolling back the application code:

```sql
-- Non-destructive rollback: drops only tables/columns introduced in feature/demo-auth
DROP TABLE IF EXISTS cleanup_audit_logs;
DROP TABLE IF EXISTS analysis_jobs;
DROP TABLE IF EXISTS quota_reservations;
DROP TABLE IF EXISTS guest_workspaces;
DROP TABLE IF EXISTS workspace_members;
ALTER TABLE user_profiles DROP COLUMN IF EXISTS account_type;
```

Take a database snapshot before dropping any tables in production.

---

## 4. Historical `local-default` Workspace Data

- **Default Runtime Isolation**: Historical rows with `owner_uid = 'local-default'` are **never** exposed to newly signed-in guests or investigators, and are explicitly protected from guest cleanup scripts (`_is_protected_permanent_account`).
- **Administrator Reassignment Script** (`backend/scripts/assign_legacy_workspace.py`):

```powershell
cd backend
# 1. Inspect existing local-default investigations without changing anything:
.venv\Scripts\python.exe -m scripts.assign_legacy_workspace --list

# 2. Preview transfer to an approved investigator UUID (dry-run without --confirm):
.venv\Scripts\python.exe -m scripts.assign_legacy_workspace --target-uid "<APPROVED_USER_UUID>"

# 3. Apply ownership transfer (re-scopes investigations, evidence_files, staging, activity, notifications):
.venv\Scripts\python.exe -m scripts.assign_legacy_workspace --target-uid "<APPROVED_USER_UUID>" --confirm
```

---

## 5. Expired Guest Workspace Cleanup

Because Azure Container Apps may scale to zero, TraceMind AI does **not** rely solely on an in-process timer.

### Enforced Access Cutoff
`supabase_auth.py` checks `guest_workspaces.expires_at <= NOW()` on every request and immediately marks expired workspaces `EXPIRED` (`HTTP 403 GUEST_WORKSPACE_EXPIRED`), blocking data access even before physical deletion completes.

### CLI Cleanup Command (Recommended for Cron / GitHub Actions Schedule)
`backend/scripts/cleanup_expired_guests.py`:

```powershell
cd backend
# Dry-run simulation (logs Audit entry, deletes nothing):
.venv\Scripts\python.exe -m scripts.cleanup_expired_guests --dry-run

# Delete expired guest records & storage objects:
.venv\Scripts\python.exe -m scripts.cleanup_expired_guests

# Also delete expired anonymous Supabase Auth users (requires SUPABASE_SERVICE_ROLE_KEY):
.venv\Scripts\python.exe -m scripts.cleanup_expired_guests --delete-auth-users
```

### HTTP Admin Cleanup Endpoint (For External Scheduler / Azure Logic App / GitHub Action)
`POST /api/admin/cleanup-guests?dry_run=false&delete_auth_users=true`
- Header: `X-Admin-Cleanup-Key: <TRACEMIND_ADMIN_CLEANUP_KEY>`

### Safety Guarantees (`backend/app/services/cleanup_service.py`)
- Skips `local-default` and any account in `TRACEMIND_ALLOWED_USER_IDS`, `workspace_members`, or `user_profiles.account_type != 'guest'`.
- Skips workspaces with `RUNNING` ML analysis jobs (`SKIPPED_ACTIVE_JOB`).
- Deletes cloud objects (`storage_service`), local upload/report directories, and DB investigation cascades idempotently (safe to retry on partial failure; records outcomes in `cleanup_audit_logs`).
