# TraceMind AI — Live Guest Mode Architecture

## 1. Purpose

Guest Mode allows hackathon judges, competition evaluators (Surakshit Bharat Innovation Challenge 2026), and faculty reviewers to test the **real TraceMind AI forensic platform and Azure-hosted ML pipeline** without permanent registration.

Guest Mode is **not** a static mockup or precomputed sandbox:
- Guest requests hit the same FastAPI routes, SQLAlchemy models, SentenceTransformer (`all-MiniLM-L6-v2`) embeddings, spaCy (`en_core_web_sm`) + forensic regex NER, ECVE engine, ChronoTrace classifier, EvidenceX verifier, gap detector, narrative builder, readiness scorer, and ReportLab PDF generator as approved investigators.

---

## 2. Authentication & Session Lifecycle

1. **Entry**: Clicking **Continue as Guest** on `/` (or visiting `/guest`) triggers `AuthContext.continueAsGuest()`.
2. **Existing Session Reuse**: Checks `supabase.auth.getSession()` first. If an active anonymous Supabase session already exists (`is_anonymous === true` or `app_metadata.provider === 'anonymous'`), the browser restores that session without minting a second guest workspace on page refresh.
3. **Anonymous Sign-In**: Otherwise calls `supabase.auth.signInAnonymously()`, generating a unique verified Supabase UUID (`sub`).
4. **Backend Initialization**: Frontend calls `GET /api/auth/session` with `Authorization: Bearer <access_token>`.
   - FastAPI verifies the JWT, confirms `GUEST_MODE_ENABLED=true`, checks API rate limits, and creates/loads a `guest_workspaces` record (`expires_at = created_at + GUEST_WORKSPACE_EXPIRY_HOURS`, default 24 hours) and a `user_profiles` row (`account_type = 'guest'`).
5. **Logout**: Clicking **End Guest Session** signs out of Supabase (`supabase.auth.signOut()`), clears cached evidence (`clearAllSessionEvidenceCache()`), removes workspace `localStorage` keys (`tracemind_active_inv:*`), resets frontend workspace state, and navigates to `/`.

---

## 3. Isolated Workspace & Storage Scoping

Every database table and object path scopes data to the verified `uid`:
- `Investigation.owner_uid == current_user.uid`
- `EvidenceFile.owner_uid == current_user.uid`
- `ArchiveStagingSession.owner_uid == current_user.uid`
- `ActivityEvent.owner_uid == current_user.uid`
- `NotificationItem.owner_uid == current_user.uid`
- `AnalysisJob.owner_uid == current_user.uid`
- Child resources (`EvidenceRecord`, `ExtractedEntity`, `TimelineEvent`, `ConsistencyFinding`, `ECVEFinding`, `VerificationDecision`, `EvidenceGap`, `InvestigationNarrative`, `ReadinessAssessment`, `ReportExportLog`) resolve via `get_owned_investigation(db, investigation_id, current_user.uid)` and secondary ID checks (`verify_investigation_ownership`).
- Cloud object keys are prefixed with `sanitize_owner_segment(owner_uid)`:
  - `originals/<owner_uid>/<investigation_id>/<filename>`
  - `working/<owner_uid>/<investigation_id>/<filename>`
  - `staging_archives/<owner_uid>/<investigation_id>/<archive_name>`
  - `reports/<investigation_id>/<owner_uid>/<report_filename>`

---

## 4. Built-In Demo Dataset (`POST /api/demo/load`)

- Requires an explicit click on **Load Demo Dataset** (no ML analysis runs automatically when visiting `/`).
- Generates a workspace-scoped deterministic investigation ID using `deterministic_id_scope(f"{owner_uid}:{target_id}")` (`DEMO-...`), preventing primary-key collisions across concurrent guests.
- Respects `enforce_investigation_creation_quota`, `enforce_upload_quota`, and `reserve_analysis_quota`, and executes the real ingestion and ML pipeline.

---

## 5. Privacy Notice & Upload Safety

Before a guest's first upload (`POST /api/evidence/upload/{id}` or `POST /api/evidence/upload-archive/{id}`):
- If `usage` / `authSession.privacy_acknowledged` is `false`, `EvidenceRepositoryPage` opens `GuestPrivacyModal` explaining that TraceMind AI is an investigative prototype, guest files are temporarily stored/processed in cloud infrastructure, and data expires after 24 hours.
- Confirming calls `POST /api/auth/guest/acknowledge`, recording `privacy_acknowledged = TRUE` and `privacy_acknowledged_at` on `guest_workspaces`.

---

## 6. Supported Guest Modules

All existing modules operate identically inside the guest workspace:
- Dashboard analytics & quick search (`⌘K`)
- Investigations CRUD
- Evidence Repository (upload, ZIP import, SHA-256 verification, preview, extracted text, delete)
- Evidence Intelligence (entities, ECVE correlations, confidence breakdown)
- ChronoTrace interactive timeline
- EvidenceX correlation graph & contradictions
- Verification Centre (accept / reject / inconclusive decisions + history)
- Evidence Gap Analysis
- Narrative Builder
- Investigation Readiness
- Forensic PDF Reports (`POST /api/reports/{id}/pdf` + download)

---

## 7. Guest UI Usage Indicators & Self-Deletion

- **Header Badge**: Compact `Guest Workspace · <remaining>` pill opens the profile menu with `GuestUsagePanel` (real progress bars for investigations, storage MB, hourly analyses, daily analyses, hourly reports, and remaining lifetime).
- **80% Advisory**: `WorkspaceContext` displays a one-time info notification per period when a quota hits `>= 80%`.
- **100% Quota Modal**: `QuotaLimitModal` explains the exhausted resource and displays backend-returned reset timing (`reset_at` / `retry_after_seconds`) while letting the evaluator continue browsing existing timelines, graphs, findings, and reports.
- **Settings (`/settings`)**: Guests can inspect workspace lifetime/quotas, click **Sign In as Investigator**, **End Guest Session**, or **Delete My Guest Workspace** (`DELETE /api/auth/guest/workspace` with confirmation modal).

---

## 8. Configurable Guest Quotas & Emergency Controls

Defaults (`backend/app/config.py`):
- `GUEST_WORKSPACE_EXPIRY_HOURS=24`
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

### Emergency Kill Switches (Server-Side)
Set any flag to `false` in Azure Container Apps environment variables without affecting approved investigators:
- `GUEST_MODE_ENABLED=false` -> Blocks new/active guest API access (`403 GUEST_MODE_DISABLED`).
- `GUEST_ML_ENABLED=false` -> Pauses guest ML runs (`503 GUEST_ML_DISABLED`) while keeping viewing/navigation working.
- `GUEST_UPLOADS_ENABLED=false` -> Pauses guest uploads & demo loads (`503 GUEST_UPLOADS_DISABLED`).
- `GUEST_REPORTS_ENABLED=false` -> Pauses guest PDF report generation (`503 GUEST_REPORTS_ENABLED` / `GUEST_REPORTS_DISABLED`).
