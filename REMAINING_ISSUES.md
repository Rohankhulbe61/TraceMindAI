# TraceMind AI — Remaining Issues, Security Notes & Recommendations

## 1. Security Audit Findings (Local Workspace Identity)

- **Shared Local-Default Workspace (`backend/app/auth/local_workspace.py`):**
  - `get_current_user` returns `LOCAL_WORKSPACE_UID = "local-default"` for every request without checking tokens or headers.
  - `verify_local_access` in `backend/app/utils/security.py` is unused dead code referencing `settings.auth_enabled` and `settings.demo_access_token` (neither attribute exists on `Settings` in `backend/app/config.py`).
  - **Risk:** Anyone who can reach the backend URL shares the same `local-default` investigations, uploaded evidence, and reviewer audit logs. Currently mitigated only by Azure Container Apps ingress IP restriction (`/32`) and CORS origin allowlist.
  - **Recommended Solution (for a separate auth phase):** Introduce JWT / OAuth2 (e.g., Supabase Auth / Microsoft Entra ID / signed bearer middleware) validating user identity into `WorkspaceUser.uid`, enforce per-user ownership on all routers, remove or wire `verify_local_access` cleanly, and store `X-Forwarded-For` / actor identity in `ReviewAuditLog` and `EvidenceProvenanceEvent`.

## 2. Remaining Performance & Architecture Items

1. **Cold `model.encode` on Unseen 900+ Records (`~19.7s`):**
   - With models preloaded at startup, `ensure_record_embeddings` (`all-MiniLM-L6-v2` CPU inference on 906 unique texts) accounts for ~76% of the 25.75s cold-DB analysis time.
   - **Next option (without downgrading model):** Pre-compute record embeddings asynchronously or during file ingestion (`upload_evidence`), or evaluate ONNX Runtime / `int8` dynamic quantization on `all-MiniLM-L6-v2` after validating cosine similarity drift (<0.01) in a separate PR.
2. **Warm Re-Analysis spaCy Cost (`~3.5s`):**
   - Warm re-runs still run `nlp.pipe` over all 906 records (`3.53s` of `5.25s`). Caching `(nlp_status, content_hash)` NLP signals or skipping unchanged records when `entities_json` and a versioned signal marker already exist would bring warm runs under `~1.5s`.
3. **Cross-Region Database Latency (Central India ↔ Supabase Europe):**
   - Local benchmark used SQLite (`0.10s` DB time). Over WAN (Central India ↔ Europe), ~38 SQL queries (`15 read + 23 write`) at ~120–180 ms RTT each will add ~4–6 seconds to analysis.
   - **Recommendation:** Co-locate Supabase PostgreSQL in an Asia/South-Asia region (e.g. Mumbai/Singapore) when convenient, or consolidate `get_current_user` + `UserProfile` + `AnalysisConfig` lookups via a short-TTL in-process cache invalidated on `PUT /api/profile` / `PUT /api/settings`.
4. **Synchronous Analysis Request Timeout Risk on Very Large Cases:**
   - `POST /api/analysis/{id}/run` executes synchronously in the HTTP request handler. For >2,500 records on 2 vCPU, HTTP proxies/browsers may time out. Moving long analyses to an async job queue / background task with status polling (`GET /api/analysis/{id}/status`) would also unlock real stage-by-stage progress in the UI.
5. **Frontend Bundle Size & Pre-Existing Lint Warnings:**
   - `vite build` produces a `1,300 KB` (`396 KB` gzip) main JS chunk warning (`@xyflow/react` + `recharts`). Dynamic/manual chunk splitting in `vite.config.ts` can reduce initial bundle size.
   - `oxlint` reports pre-existing non-blocking warnings (`react(set-state-in-effect)` and `react(only-export-components)`) in `ReportsPage.tsx`, `SettingsPage.tsx`, `NarrativeBuilderPage.tsx`, `EvidenceHistoryPage.tsx`, `WorkspaceContext.tsx`, and `ThemeContext.tsx`.
6. **CI/CD Improvements (`.github/workflows/azure-deploy.yml`):**
   - Consider pinning package versions (`pip freeze` / lockfile) or Docker BuildKit layer caching (`type=gha`) to speed up CI image builds, and running the full `pytest` suite (including `test_analysis_optimization.py`) in CI instead of only `tests/test_engines.py`.
   - Note: `backend/Dockerfile.azure` and `.github/workflows/azure-deploy.yml` were preserved intact (with only `TOKENIZERS_PARALLELISM=false` and thread env vars added to `Dockerfile.azure`).
