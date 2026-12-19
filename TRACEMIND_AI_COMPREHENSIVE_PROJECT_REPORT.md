# TraceMind AI — Comprehensive Repository Inspection & Project Handover Report

**Repository Path:** `TraceMindAI` (`https://github.com/Rohankhulbe61/TraceMindAI`)  
**Production URL (Vercel Multi-Service):** `https://tracemindai-cyan.vercel.app/`  
**Latest Verified Commit:** `442f8bb` (`feat: integrate Vercel Web Analytics into frontend`)  
**Competition Context:** Surakshit Bharat Innovation Challenge 2026 (BPR&D – Central Detective Training Institute, Ghaziabad, in association with Amity University Uttar Pradesh)  
**Inspection Scope:** Full read-only audit of backend (`FastAPI`, `SQLAlchemy` 19-table schema, 21 service modules, 9 API routers / 47 REST endpoints, 4 test suites), frontend (`React 19`, `Vite 8`, 12 pages, 6 components, contexts, Firebase/Firestore clients), deployment configs (`vercel.json`, `requirements*.txt`, `.vercelignore`), Firebase security rules (`firestore.rules`, `storage.rules`), and synthetic sample artifacts.

---

## Executive Summary

**TraceMind AI** (*"An Integrated Explainable AI Framework for Cross-Source Digital Evidence Correlation, Cybercrime Timeline Reconstruction and Evidence Consistency Analysis"*) is a full-stack digital forensics assistance prototype built with a **React 19 + TypeScript + Vite** SPA frontend and a **Python 3.12 + FastAPI + SQLAlchemy** backend deployed as a dual-service Vercel project (`services.frontend` + `services.backend`).

At the time of inspection, the repository is in an **active, functional MVP/prototype stage** featuring:
- A complete local investigator workspace (`uid = "local-default"`) after a recent architectural pivot that removed mandatory Google/Firebase OAuth sign-in (`local_workspace.py`).
- Four core analytical subsystems (**TraceMind Core**, **ChronoTrace**, **EvidenceX**, and **ECVE**) plus seven advanced investigative workflows (**Intelligent Entity Resolution**, **8-Category Evidence Gap Detection**, **Evidence Provenance & SHA-256 Re-verification**, **Narrative Builder**, **Reversible Finding Deduplication**, **Natural Language Rule-Based Search**, and **Investigation Readiness Assessment**).
- Dual runtime capability: a **full local ML environment** (`backend/requirements-full.txt` with `SentenceTransformer("all-MiniLM-L6-v2")` + `spaCy("en_core_web_sm")`) and a **serverless lean mode** (`backend/requirements.txt`, deployed on Vercel to stay under the 500 MB Lambda cap) that gracefully degrades to pure-Python sparse unigram+bigram TF-IDF and regex-based Named Entity Recognition.

**Key Critical Findings for Collaborating Engineers / AI Assistants:**
1. **Mostly Deterministic Rule/Heuristic Intelligence:** Aside from optional pretrained `SentenceTransformer` embeddings and `spaCy` NER (no custom model training or fine-tuning exists anywhere), all consistency rules, gap detectors, narrative generation, NL search parsing, timeline checks, and readiness scoring are deterministic Python rules/formulas.
2. **Vercel Ephemeral Storage Architecture:** Because `vercel.json` defaults to SQLite under `/tmp/tracemind/tracemind.db` when `TRACEMIND_DB_URL`/`DATABASE_URL`/`POSTGRES_URL` is unset, `ownership.py` and `demo_service.py` auto-hydrate `DEMO-SYNTHETIC01` using deterministic SHA-1 IDs on serverless cold starts. Without external Postgres (`psycopg[binary]` is already installed in `requirements.txt`) and object storage, user uploads on Vercel do not persist across container recycles.
3. **Authentication & Security Rules Mismatch:** Authentication is currently disabled on all 47 REST endpoints (`get_current_user` returns `local-default`), `verify_local_access` in `backend/app/utils/security.py` is dead and references removed `Settings` attributes, and `firestore.rules`/`storage.rules` strictly require `request.auth != null`—meaning optional client-side Firebase cloud mirroring fails with `PERMISSION_DENIED` if configured while auth is absent.
4. **Code & Test Discrepancies Found:** Two backend `pytest` tests failed during execution because `conftest.py` does not isolate `settings.reports_dir` into `tmp_path` (`FileNotFoundError` inside OneDrive `backend/reports_output`); `gap_detection_service.py:444-464` checks legacy consistency enum names that `consistency_service.py` never emits; and several frontend UX edge cases exist (e.g., `EvidenceXPage.tsx` hardcoding `"Lead Investigator"` and `SettingsPage.tsx` making `displayName` non-editable).

---

## 1. Repository Inspection

### 1.1 Active Implementation vs. Historical Remnants
Git history (`5084a66` -> `259e46d` -> `f5de026` -> `9f7cc19` -> `9199cd8` -> `442f8bb`) and codebase inspection reveal the exact evolution of the codebase:
- **Active Architecture:** Direct-access local workspace (`backend/app/auth/local_workspace.py`) without login screens, styled in the **Burgundy & Copper** design system (`frontend/src/styles/theme.css`), deployed to Vercel Services (`vercel.json`) with lean Python runtime (`backend/requirements.txt`) and `@vercel/analytics/react` (`frontend/src/App.tsx`).
- **Remnants of Earlier Iterations Still Present:**
  - **Firebase Auth Removal Artifacts:** `firestore.rules` and `storage.rules` still require `request.auth.uid == userId`; `frontend/package.json` retains `firebase@^13.4.0` with write-only Firestore/Storage helpers (`frontend/src/services/firestore.ts`) missing any live read/hydration calls (`fetchUserProfileFromFirestore`, `syncActivityToFirestore`, and `fetchRecentInvestigationsFromFirestore` are unused outside test mocks); `backend/app/api/investigations.py:1` retains a stale docstring referencing `"verified Firebase user"`; and `backend/.venv` still has `firebase_admin==7.8.0` installed (absent from both `requirements.txt` and `requirements-full.txt`).
  - **Old Auth Token Guard Artifact:** `backend/app/utils/security.py:71-90` defines `verify_local_access()` reading `settings.auth_enabled` and `settings.demo_access_token`—neither attribute exists on `Settings` in `backend/app/config.py`, and no route uses `Depends(verify_local_access)`, even though `AnalysisConfig.local_auth_enabled` (`entities.py:323`) is still surfaced by `GET/PUT /api/settings`.
  - **Old Vite Starter Assets & Theme Favicon:** Unused Vite starter files (`frontend/src/App.css`, `frontend/src/assets/hero.png`, `react.svg`, `vite.svg`, `frontend/public/favicon.svg`, `icons.svg`) remain on disk, and `frontend/index.html:9` still embeds a `#10151D`/`#6EAAA1` (old slate/teal) SVG favicon instead of Burgundy/Copper.
  - **Untracked / Generated Root & Sample Artifacts:** `TraceMindAI_DerArchitekt_Refined.{pdf,ppt,pptx}` sit untracked in repo root; `backend/sample_data/incident_report.pdf` shows a binary working-tree modification (`3868 -> 3868 bytes` from startup regeneration via `write_sample_files_to_disk` + timestamp differences); and 24 generated PDFs sit in `backend/reports_output/`.

### 1.2 Environment & Dependency Inventory (Versions Observed)

**Backend Lean (`backend/requirements.txt`) & Full (`backend/requirements-full.txt`) vs. Installed `.venv` (`Python 3.12.10`):**
- Web & Validation: `fastapi>=0.115.0` (`.venv`: `0.165.2`), `uvicorn[standard]>=0.30.0` (`0.55.0`), `pydantic>=2.7.0` (`2.14.4`), `pydantic-settings>=2.2.0` (`2.16.4`), `python-multipart>=0.0.9` (`0.0.34`)
- Persistence: `sqlalchemy>=2.0.30` (`2.1.10`), `psycopg[binary]>=3.2.0`
- Parsing & PDF: `pymupdf>=1.24.0` (`2.2`), `python-docx>=1.1.0` (`1.2.0`), `python-dateutil>=2.9.0` (`4.0.0`), `reportlab>=4.2.0` (`5.1.3`)
- Graph: `networkx>=3.3` (`3.7`)
- Full ML & Testing (`requirements-full.txt` only): `scikit-learn>=1.5.0` (`1.9.1`), `numpy>=1.26.0` (`2.5.5`), `spacy>=3.7.0,<3.9.0` (`3.8.18` + `en_core_web_sm==3.8.0`), `sentence-transformers>=3.0.0` (`6.3.0` + `torch==2.15.0` + `transformers==5.26.0`), `pytest>=8.2.0` (`9.2.0`), `httpx>=0.27.0` (`0.28.1`)
- Unused in `.venv` (installed outside requirements): `pandas==3.1.2` (not imported anywhere in `backend/app/`), `firebase_admin==7.8.0`, `playwright==1.65.3`

**Frontend (`frontend/package.json`):**
- Core: `react@^19.3.1`, `react-dom@^19.3.1`, `react-router-dom@^7.18.7`, `typescript@~7.0.2`, `vite@^8.4.0`, `@vitejs/plugin-react@^6.3.0`
- UI & Charts: `tailwindcss@^4.3.5`, `@tailwindcss/vite@^4.3.5`, `lucide-react@^1.88.0`, `framer-motion@^15.0.1`, `recharts@^3.11.3`
- Graph: `@xyflow/react@^13.0.3`, `@dagrejs/dagre@^3.1.4`
- Cloud & Telemetry: `firebase@^13.4.0`, `@vercel/analytics@^2.0.1`
- Test & Lint: `vitest@^5.1.2`, `@testing-library/react@^16.3.3`, `@testing-library/jest-dom@^8.0.0`, `@testing-library/user-event@^14.6.14`, `jsdom@^31.0.1`, `oxlint@^1.94.0`

---

## 2. Project Overview

- **Project Name:** TraceMind AI
- **Full Title:** *An Integrated Explainable AI Framework for Cross-Source Digital Evidence Correlation, Cybercrime Timeline Reconstruction and Evidence Consistency Analysis*
- **Tagline:** *"Connect the Evidence. Reconstruct the Incident. Verify the Truth."*
- **Problem Addressed:** Cybercrime investigations routinely span fragmented, heterogeneous files (emails, chats, server/authentication logs, transaction CSVs, PDFs, DOCX reports) with inconsistent naming, missing timestamps, and mismatched timezones. Investigators spend disproportionate effort manually linking aliases/identifiers across files, ordering multi-source events, spotting contradictions, and discovering missing supporting artifacts.
- **Target Users & Stakeholders:** Digital forensics analysts, cybercrime investigators, incident response (IR) leads, legal/compliance reviewers, and hackathon/academic evaluators (CDTI / BPR&D stakeholders).
- **Core Objectives:**
  1. Preserve original evidence untouched via SHA-256 digests and working-copy isolation.
  2. Discover cross-source correlations using hybrid semantic, entity, and temporal signals—surfacing matches even when terminology differs (e.g., `"payment was initiated"` vs `"transfer request was submitted"` when `SentenceTransformer` is loaded).
  3. Reconstruct unified UTC-normalized timelines alongside verbatim timestamps while flagging sequence inversions and discrepancies.
  4. Identify contradictions and missing supporting evidence via reproducible, explainable checks.
  5. Enforce human-in-the-loop review (`ACCEPTED` / `REJECTED` / `INCONCLUSIVE`, never auto-attributing guilt or auto-merging entities).
- **Differentiation from Conventional Forensic Tools:** Unlike disk-imaging suites (Autopsy/EnCase/FTK) focused on low-level filesystem carving or generic SIEM tools focused solely on log aggregation, TraceMind AI unifies document-level narrative evidence (emails, chats, Word/PDF reports) with structured logs inside an **epistemic 3-tier verification model (ECVE)**, **8-category Evidence Gap Detection** with missing-item graph placeholders, and **reversible finding deduplication**.
- **Intended Real-World Applications:** Preliminary multi-source triage for financial fraud, BEC/unauthorized wire disputes, insider data-exfiltration review, and post-incident IR case dossiers.
- **Current Development Stage:** **Functional End-to-End Hackathon Prototype / MVP.** Works directly on synthetic and small multi-file cases; explicitly warns across UI, API, provenance logs, and PDF reports that it is *not* a certified forensic acquisition or judicial chain-of-custody system.

---

## 3. Core Module Analysis

### A. TraceMind Core (`ingestion_service.py`, `extraction_service.py`, `entity_service.py`, `embedding_service.py`, `correlation_service.py`)
- **Ingestion & Extraction:** Multi-file upload validates extension, MIME, size (`<= 25 MB`), and magic bytes (`ingestion_service.py:34-81`), writes immutable bytes to `uploads/originals/{inv_id}/`, copies via `shutil.copy2` to `uploads/working/{inv_id}/`, and parses:
  - PDF (`pymupdf` page paragraph/3-line chunks)
  - EML (`email.parser.BytesParser` headers `From/To/Cc/Subject/Date/Message-ID/Received/X-Originating-IP` + plain/stripped-HTML body paragraphs inheriting header `Date`)
  - TXT (line-by-line)
  - CSV (`csv.DictReader` auto-detecting timestamp columns via `TIMESTAMP_COLUMN_HINTS`)
  - DOCX (`python-docx` paragraphs + tables)
- **Entity Extraction (`entity_service.py`):** Runs 7 compiled forensic regexes (`EMAIL`, `IP_ADDRESS`, `TRANSACTION_ID`, `ACCOUNT_ID`, `REF_ID`, `AMOUNT`, `USERNAME`) + CSV/EML structured key mapping (`from`/`sender` -> `EMAIL`, `user`/`person`/`name` -> `PERSON`, `ip` -> `IP_ADDRESS`, etc.) + optional `spaCy` NER (`PERSON`, `ORGANISATION`, `LOCATION`, `DATE`, `TIME`) on up to 4,000 characters.
- **Cross-Source Correlation & Graph (`correlation_service.py`):** Computes $N \times N$ semantic cosine similarity $E$, weighted exact/fuzzy entity overlap $M = \min(1.0, 0.55 \cdot \text{exact\_strong} + 0.30 \cdot \text{exact\_other} + 0.25 \cdot \text{fuzzy\_sum})$ (with `SequenceMatcher >= 0.82` on `PERSON`/`ORGANISATION`), and exponential temporal decay $T = e^{-\Delta t_{\text{hours}} / 6.0}$. Pairs across distinct `evidence_id`s are scored using $S = w_E E + w_M M + w_T T$ (renormalizing $w_E, w_M$ if $T$ is `None`), filtered (`sem_e >= 0.22 or ent_m > 0`, accepted if `S >= threshold or sem_e >= 0.48 or ent_m >= 0.50`), capped at 45 pairs, and rendered into a `nx.MultiGraph` (`build_evidence_graph`).
- **Explainability:** Every correlation stores `score_breakdown_json` containing exact `semantic_E`, `entity_M`, `temporal_T`, `effective_weights`, `temporal_missing`, and the applied formula string, plus source record citations.

| Category | Capabilities |
|---|---|
| **Fully Implemented** | Multi-format extraction (PDF/EML/TXT/CSV/DOCX), regex + structured NER, 3-tier embeddings (ST / sklearn TF-IDF / pure-Python TF-IDF), hybrid score + missing-temporal renormalization, 6-mode record search, NetworkX multi-graph + React Flow/Dagre UI (Focused/Clustered/Full + Expand Neighbours + JSON export). |
| **Partially Implemented** | Neural semantic matching & statistical NER depend on `requirements-full.txt` (absent on Vercel serverless lean builds); Pure-Python TF-IDF does not persist `embedding_json` to SQLite (`embedding_service.py:143-147`); Entity Resolution co-occurrence heuristics only cover predefined patterns. |
| **Placeholder / Simulated** | Demo case generation (`demo_service.py`), graph `Missing evidence` placeholder nodes (`[GAP]` nodes representing absent artifacts). |
| **Planned / Unimplemented** | OCR for scanned PDFs/images, binary/PCAP/EVTX/SQLite artifact parsing, async background worker queue for huge corpora (45-pair cap / $O(N^2)$ synchronous loop). |

---

### B. ChronoTrace (`timestamp_utils.py`, `timeline_service.py`)
- **Timestamp Extraction & Normalization (`timestamp_utils.py`):** Applies ordered regex patterns (ISO 8601, RFC 2822 email `Date`, `DD MMM YYYY HH:MM(:SS)`, `DD/MM/YYYY HH:MM(:SS)`, plus separate `DATE_ONLY` + `TIME_ONLY` combination), rejects sentinel strings (`MISSING`, `N/A`, `NA`, `NONE`, `NULL`, `UNKNOWN`, `-`), recognizes TZ abbreviations (`IST`, `UTC`, `GMT`, `EST`, `EDT`, `PST`, `PDT`, `CET`, `SGT`) and numeric offsets, parses with `dateutil.parser.parse(..., fuzzy=True)`, and converts to UTC (`datetime` with `timezone.utc`). Naive datetimes default to `IST` (`UTC+05:30`) and record `"IST (assumed)"`.
- **Event Filtering & Timeline Reconstruction (`timeline_service.py`):** Filters `EvidenceRecord`s using `is_event_worthy_record()` (timestamp present, missing-TS markers, or 23 `EVENT_KEYWORDS`), classifies into 6 categories (`AUTHENTICATION`, `TRANSACTION`, `COMMUNICATION`, `SYSTEM_LOG`, `INCIDENT_REPORT`, `GENERAL`), and marks `MISSING_TIMESTAMP` if timestamp is missing or structured `time`/`date` keys hold sentinel strings.
- **Discrepancy & Sequence Checks (`timeline_service.py:138-280`):** Groups dated events by `TRANSACTION_ID` or `ACCOUNT_ID` and checks cross-file pairs for: (a) timestamp divergence `>= 45` minutes (note: code comment on L165 says `> 30 minutes`, implementation checks `>= 45`), and (b) sequence inversion (`executed`/`processed`/`completed` recorded earlier than `initiated`/`request`). Also computes 30-minute temporal clusters, timezone breakdown, missing-timestamp file counts, and 4-stage sequence completeness (`AUTHENTICATION`, `COMMUNICATION`, `SYSTEM_LOG`, `TRANSACTION`).

| Category | Capabilities |
|---|---|
| **Fully Implemented** | Verbatim + UTC normalization, timezone preservation/assumption flagging, 6-category event classification, missing-timestamp flagging, cross-file `>= 45` min & sequence-inversion flagging, 30-min clustering, timezone distribution, horizontal strip & Recharts bar chart. |
| **Partially Implemented** | Default timezone `"Asia/Kolkata"` in `UserProfile`/`AnalysisConfig` (`default_timezone`) is **not wired** into `parse_timestamp_to_utc()` (which hardcodes `default_tz_name="IST"`). Frontend `ChronoTracePage` multi-day bar chart buckets by `HH:MM UTC` only, collapsing distinct days, and lacks a `category` dropdown despite backend support. |
| **Placeholder / Simulated** | None (all events originate from extracted records). |
| **Planned / Unimplemented** | NTP/drift modeling, EXIF/PDF-creation vs body-date cross-validation beyond EML headers, DST-aware IANA zone mapping inside `TZ_INFOS`. |

---

### C. EvidenceX (`consistency_service.py`)
- **Detection Methodology:** **100% deterministic rule-based** cross-record comparison (zero NLP/embedding calls inside `consistency_service.py`). Implements 6 detectors:
  1. `TRANSACTION_MISMATCH` (`HIGH`): Cross-file pairs sharing normalized `TRANSACTION_ID` with disjoint numeric amounts extracted from structured `amount`/`value`/`inr`/`total` fields or `AMOUNT_NUM_RE`.
  2. `TIMESTAMP_MISMATCH` (`HIGH` if `>= 90` min, else `MEDIUM`): Cross-file pairs sharing `TRANSACTION_ID` differing by `>= 45` minutes.
  3. `CONFLICTING_STATEMENTS` (`HIGH`): Cross-file pairs sharing `TRANSACTION_ID` where one matches `AFFIRM_WORDS` (`authorized`, `approved`, `confirmed`, `valid`, `verified`, `initiated by user`) and the other matches `DENIAL_WORDS` (`unauthorized`, `not authorized`, `never requested`, `did not initiate`, `denied`, `disputed`, `unknown`).
  4. `ENTITY_MISMATCH` (`MEDIUM`): Cross-file pairs sharing `ACCOUNT_ID` with disjoint `PERSON` entities.
  5. `METADATA_DISCREPANCY` (`MEDIUM`): EML record with `from` + `x_originating_ip` compared against another file referencing that email and a differing `IP_ADDRESS`.
  6. `MISSING_INFORMATION` (`LOW`): Emitted directly for each `TimelineEvent` with `timestamp_status == "MISSING_TIMESTAMP"`.
- **Non-Accusatory Framing:** Explanations explicitly instruct human review (e.g., clock skew, currency conversion, spoofed IP, proxy routing) and never assert fraud or tampering.

| Category | Capabilities |
|---|---|
| **Fully Implemented** | All 6 rule-based detectors, side-by-side Record A / Record B comparison UI with source modal jump, human review actions (`ACCEPTED` / `INCONCLUSIVE` / `REJECTED`). |
| **Partially Implemented** | Amount extraction strips currency symbols and compares raw numbers without currency conversion (INR vs USD same numeric value wouldn't flag; ₹25,000 vs ₹25,000.00 depends on float parsing). `EvidenceXPage` hardcodes reviewer `"Lead Investigator"` and skips `refreshInvestigations()`. |
| **Placeholder / Simulated** | README/initial prompt mentions *"Optional LLM-assisted explanations"*—**no LLM integration exists anywhere in the repo**. |
| **Planned / Unimplemented** | LLM-assisted natural-language explanations, NLI contradiction classification, cross-currency/tax tolerance normalization, EXIF/PDF XMP metadata comparison. |

---

### D. ECVE & Advanced Investigative Modules

1. **ECVE (`verification_service.py`, `deduplication_service.py`):**
   - Classifies every investigation output into **Level 1 (`OBSERVED_FACT`)**, **Level 2 (`CORRELATED_FINDING` with `score_breakdown_json` and `LOW`/`MODERATE`/`HIGH_UNCERTAINTY` cutoffs at `0.68` / `0.45`)**, and **Level 3 (`INVESTIGATIVE_HYPOTHESIS` from `ConsistencyFinding`s + multi-file `>= 3` file syntheses with `REQUIRES_CORROBORATION`)**.
   - Investigator reviews (`PENDING`, `ACCEPTED`, `REJECTED`, `INCONCLUSIVE`) update the target record, append an immutable `ReviewAuditLog` row, and emit a `FINDING_VERIFIED` provenance event.
   - `deduplication_service.py` reversibly clusters `CORRELATED_FINDING` pairs sharing exact supporting records or same evidence IDs + `SequenceMatcher >= 0.72` (`>= 0.82` on `ConsistencyFinding` titles) into toggleable `FindingGroup` rows.
2. **Evidence Integrity & Provenance (`integrity_service.py`, `provenance_service.py`):**
   - Dual-directory storage (`originals/` vs `working/`), SHA-256 on ingestion + chunked 64 KB re-verification (`POST /api/provenance/{evidence_id}/reverify`), explicit non-custody `PROVENANCE_DISCLAIMER`, and `EvidenceProvenanceEvent` timeline.
3. **Intelligent Entity Resolution (`entity_resolution_service.py`):**
   - Generates cross-source candidate links (surface-form differences `0.96`, punctuation-normalized IDs `0.94`, `PERSON <-> EMAIL` local-part/initial match `0.72–0.88`, `PERSON <-> PERSON` initials/`SequenceMatcher >= 0.76` `0.82–0.92`, `EMAIL <-> EMAIL` same local part `0.79`, `PERSON/EMAIL + ACCOUNT_ID` co-occurrence `0.68–0.89`, cutoff `>= 0.65`). Preserves `CONFIRMED`/`REJECTED` decisions across re-runs; **never auto-merges**.
4. **8-Category Evidence Gap Detection (`gap_detection_service.py`):**
   - Deterministic SHA-1 fingerprint preserves investigator statuses (`NEW`, `UNDER_REVIEW`, `EXPLAINED`, `RESOLVED`, `INCONCLUSIVE`) + `GapResolutionHistory`. Implements 8 categories (`MISSING_REFERENCED_RECORD`, `MISSING_TRANSACTION_CONFIRMATION`, `MISSING_SUPPORTING_COMMUNICATION`, `INCOMPLETE_EVENT_SEQUENCE`, `UNRESOLVED_ENTITY_REFERENCE`, `MISSING_TIMESTAMP`, `MISSING_SOURCE_INFORMATION`, `MISSING_CORROBORATION`). *(Note: `MISSING_CORROBORATION` lines 444–464 contain a dead rule checking obsolete consistency types.)*
5. **Narrative Builder (`narrative_service.py`):** Deterministic Markdown + JSON assembly separating Observed Facts, Algorithmic Correlations, Hypotheses, and Unresolved Gaps (`edited_summary` & `reviewer_notes` editable without mutating evidence).
6. **Natural Language Search (`nl_search_service.py`):** Pure regex/keyword intent parser (`ACC_PAT`, `TXN_PAT`, `EMAIL_PAT`, `IP_PAT`, `after HH(:MM)`, intent booleans) querying SQLite tables + `search_records`—no LLM involved.
7. **Readiness Assessment (`readiness_service.py`):** Starts at `100.0`, deducts weighted penalties for `<2` files (`-22`), high/non-high open gaps, pending ER candidates, open inconsistencies, unverified finding ratio, and incomplete timestamps, classifying into `READY_FOR_REVIEW`, `REVIEW_RECOMMENDED`, or `SIGNIFICANT_EVIDENCE_GAPS`.

---

## 4. Complete Technical Architecture

### 4.1 System & Deployment Topology

```mermaid
flowchart LR
    U["Investigator Browser (Desktop / Tablet / Mobile)"] -->|HTTPS GET / POST| V["Vercel Edge Routing (vercel.json)"]
    V -->|"/(.*)"| FE["Frontend Service (React 19 + Vite 8 Static SPA)"]
    V -->|"/api/(.*)"| BE["Backend Service (FastAPI + Uvicorn ASGI)"]
    FE -->|"REST /api/* JSON & Blobs"| V
    FE -->|"Web Analytics (/_vercel/insights/*)"| VA["Vercel Web Analytics"]
    FE -.->|"Optional Write-Only Mirror (Disabled if unconfigured; blocked by auth rules)"| FB["Firebase Firestore & Storage"]
    BE -->|"SQLAlchemy ORM"| DB["SQLite (Local tracemind.db / Vercel /tmp/tracemind/tracemind.db) or Postgres (DATABASE_URL)"]
    BE -->|"Immutable Original Bytes & Working Copies"| FS["Local Disk or Serverless /tmp/tracemind/uploads"]
    BE -->|"ReportLab A4 PDF"| RP["reports_output / /tmp/tracemind/reports_output"]
```

### 4.2 Evidence Processing & Intelligence Pipeline Data Flow

```mermaid
flowchart TD
    UP["1. Upload (.pdf, .eml, .txt, .csv, .docx)"] --> VAL["2. Validate Extension, MIME, <=25MB, Magic Bytes"]
    VAL --> HASH["3. SHA-256 Digest + Immutable originals/ + working/ Copy"]
    HASH --> EXT["4. Format Dispatch Extraction (working/ only) -> EvidenceRecord Rows"]
    EXT --> NER["5. NER: 7 Regexes + Structured Fields + Optional spaCy (en_core_web_sm)"]
    NER --> EMB["6. Embeddings: Tier 1 ST (MiniLM-L6-v2) -> Tier 2 sklearn TF-IDF -> Tier 3 Pure-Python TF-IDF"]
    EMB --> CORR["7. TraceMind Core: Hybrid S = wE*E + wM*M + wT*T (Top 45 Cross-File Pairs)"]
    NER --> CT["8. ChronoTrace: UTC Normalization, >=45m & Inversion Flags, Clusters"]
    CT --> EX["9. EvidenceX: 6 Deterministic Conflict Rules"]
    CORR --> ECVE["10. ECVE: Levels 1 / 2 / 3 + Reversible FindingGroups"]
    EX --> ECVE
    NER --> ER["11. Entity Resolution Candidates (Never Auto-Merged)"]
    EX --> GAP["12. 8-Category Gap Detection + SHA-1 Fingerprint Status Preservation"]
    CT --> GAP
    ER --> GAP
    ECVE --> NAR["13. Narrative Builder + Quantitative Readiness Score + Provenance Log"]
    GAP --> NAR
```

### 4.3 Frontend, Backend, Auth & Lifecycle Details
- **Frontend (`frontend/src/`):** React 19 SPA with `ThemeProvider` (`dark`/`light`/`system` in `localStorage`) -> `BrowserRouter` -> `WorkspaceProvider` (`local-default` context, active investigation in `localStorage`, notifications, toasts, evidence drawer, `Ctrl/Cmd+K` command palette) -> `AppRoutes` (eager `DashboardPage` + 11 `React.lazy` pages) + `@vercel/analytics/react`.
- **Backend (`backend/app/main.py`):** FastAPI `2.0.0` app with `CORSMiddleware` (origins from `TRACEMIND_CORS_ORIGINS` + `VERCEL_*` env vars), startup `lifespan` initializing SQLAlchemy tables/lightweight column migrations (`ensure_runtime_initialized`), and 9 modular routers (`/api/*`).
- **Database Strategy (`backend/app/database.py` & `config.py`):** Resolves `TRACEMIND_DB_URL` -> `DATABASE_URL` -> `POSTGRES_URL` (normalizing `postgres://` and `postgresql://` to `postgresql+psycopg://`) else SQLite (`RUNTIME_WRITABLE_DIR/tracemind.db`, which is `/tmp/tracemind/tracemind.db` on Vercel). Enables `PRAGMA foreign_keys=ON` on every SQLite connection and runs idempotent `ALTER TABLE` migrations on `investigations` and `evidence_files`.
- **Authentication:** Removed at runtime (`local_workspace.py:53-61` unconditionally returns `WorkspaceUser(uid="local-default")`). Ownership checks filter by `owner_uid == current_user.uid` (`ownership.py`).

---

## 5. Feature Inventory

| Feature | Description | Implementation Status | Relevant Files | Dependencies |
|---|---|---|---|---|
| **Investigation Dashboard & Charts** | Live KPI cards (clickable), 3 Recharts visuals, attention queue, readiness card, activity feed, onboarding empty state | **Implemented** | `DashboardPage.tsx`, `api/system.py` | Recharts, SQLAlchemy |
| **Investigation CRUD & Switcher** | Create/list/archive/restore/delete investigations; persistent active-case selector | **Implemented** *(no title/notes edit UI; delete has no confirm dialog)* | `InvestigationsPage.tsx`, `Layout.tsx`, `api/investigations.py` | FastAPI, SQLAlchemy |
| **Multi-Format Evidence Upload & Repo** | Multi-file upload (PDF/EML/TXT/CSV/DOCX), SHA-256 hashing, working copy isolation, search/filter/pagination, download | **Implemented** *(Cloud mode blocked by `storage.rules` without auth)* | `EvidenceRepositoryPage.tsx`, `EvidenceViewerModal.tsx`, `api/evidence.py`, `ingestion_service.py`, `extraction_service.py` | PyMuPDF, python-docx, email |
| **TraceMind Core Search & Correlation** | Hybrid/semantic/entity/txn/email/keyword search; cross-file weighted scoring (`E`, `M`, `T`) with weight renormalization | **Implemented** *(serverless runs pure-Python TF-IDF, not dense ST)* | `EvidenceIntelligencePage.tsx`, `api/analysis.py`, `embedding_service.py`, `correlation_service.py` | Optional `sentence-transformers`, `scikit-learn` |
| **Interactive Evidence Relationship Graph** | React Flow + Dagre (`LR`/`TB`), Focused Core / Clustered / All-Nodes modes, Expand Neighbours, edge/node filters, `[GAP]` placeholders, JSON export | **Implemented** *(minor layout offset & unused `clusters` prop bug)* | `EvidenceGraphCanvas.tsx`, `EvidenceIntelligencePage.tsx`, `correlation_service.py` | `@xyflow/react`, `@dagrejs/dagre`, NetworkX |
| **ChronoTrace Timeline** | UTC normalization, preserved verbatim timestamps, sequence strip, stacked Recharts bar chart, discrepancy & inversion flags, 4-stage completeness | **Implemented** *(bar chart merges multi-day `HH:MM`)* | `ChronoTracePage.tsx`, `api/timeline.py`, `timeline_service.py`, `timestamp_utils.py` | `python-dateutil`, Recharts |
| **EvidenceX Consistency Analysis** | 6 deterministic cross-record contradiction detectors + side-by-side comparison cards + quick confirm/dismiss | **Implemented** *(hardcodes reviewer name in UI)* | `EvidenceXPage.tsx`, `api/consistency.py`, `consistency_service.py` | SQLAlchemy |
| **ECVE Verification Centre & Deduplication** | 3-tier verification tabs, immutable `ReviewAuditLog`, reversible `FindingGroup` deduplication toggle | **Implemented** | `VerificationCentrePage.tsx`, `api/verification.py`, `api/intelligence.py`, `verification_service.py`, `deduplication_service.py` | `difflib` |
| **Intelligent Entity Resolution** | Proposes cross-source identity links; human `CONFIRMED`/`REJECTED`; preserves prior decisions; never auto-merges | **Implemented** | `EvidenceIntelligencePage.tsx`, `api/intelligence.py`, `entity_resolution_service.py` | `difflib` |
| **8-Category Evidence Gap Detection** | Rule/graph/sequence checks with deterministic SHA-1 fingerprints, status workflow, resolution history, and refresh | **Implemented** *(1 dead consistency branch L444–464)* | `EvidenceGapAnalysisPage.tsx`, `api/intelligence.py`, `gap_detection_service.py` | `hashlib`, SQLAlchemy |
| **Provenance & Integrity History** | Application-level timeline of uploads, hashes, extractions, analyses, reviews, reports + on-demand SHA-256 re-verification | **Implemented** | `EvidenceHistoryPage.tsx`, `provenance_service.py`, `integrity_service.py` | `hashlib` |
| **Narrative Builder & Readiness** | Evidence-cited editable Markdown summary + epistemic breakdown + 0–100 quantitative readiness score | **Implemented** | `NarrativeBuilderPage.tsx`, `narrative_service.py`, `readiness_service.py` | FastAPI |
| **Natural Language Search & Global Cmd+K** | Plain-English investigative query parser (`nl_search_service`) + global `Ctrl/Cmd+K` search palette across 5 entity types | **Implemented** *(regex/keyword rules, no LLM)* | `CommandPalette.tsx`, `EvidenceIntelligencePage.tsx`, `nl_search_service.py`, `api/system.py` | FastAPI |
| **PDF Dossier Report Export** | 10+ section ReportLab A4 PDF dossier with executive summary, tables, methodology, gaps, human decisions, and limitations | **Implemented** *(2 tests fail on OneDrive `reports_output`)* | `ReportsPage.tsx`, `api/reports.py`, `report_service.py` | `reportlab` |
| **Workspace Settings & Theme Switcher** | Burgundy & Copper Dark/Light/System CSS variables, weight tuning (`E`/`M`/`T`/threshold), timezone, storage mode | **Implemented** *(`displayName` not editable; `default_timezone` unused by parser)* | `SettingsPage.tsx`, `ThemeContext.tsx`, `theme.css`, `api/system.py` | React Context |
| **Demo Dataset & Vercel Web Analytics** | 8-file synthetic fraud scenario (`DEMO-SYNTHETIC01` cold-start hydration on Vercel) + `@vercel/analytics/react` | **Implemented** | `demo_service.py`, `ownership.py`, `App.tsx` | `@vercel/analytics`, PyMuPDF |
| **Google Auth / Multi-User Cloud Sync** | Login UI removed; Firestore client is write-only mirror with no auth session (`local-default` fails `firestore.rules`) | **Removed / Broken Mirror** | `firebase.ts`, `firestore.ts`, `firestore.rules`, `storage.rules` | `firebase` |

---

## 6. AI/ML and Intelligence Audit

TraceMind AI deliberately avoids black-box attribution, **contains zero model training or fine-tuning code**, and relies overwhelmingly on deterministic rules augmented by two optional pretrained models in local full mode:

| Technique / Component | Purpose | Library / Framework | Input -> Output | Pretrained / Trained / Rules | Confidence / Score Meaning & Explainability | Limitations & False Positives |
|---|---|---|---|---|---|---|
| **Sentence Embeddings (Tier 1)** | Cross-source paraphrase matching (e.g. payment vs transfer) | `sentence-transformers` (`all-MiniLM-L6-v2`) + `numpy` + `sklearn` | `EvidenceRecord.content` -> 384-d L2-normalized vector cached in `embedding_json` | **Pretrained inference** (no training; skipped on Vercel lean build) | Cosine similarity $[0,1]$; purely lexical/contextual semantic closeness, *not* evidentiary probability | Requires ~1GB+ PyTorch stack; high cosine on generic boilerplate emails/headers (`"Sincerely"`, CSV column words) |
| **TF-IDF Similarity (Tier 2 & Tier 3)** | Serverless / dependency-free fallback similarity | `scikit-learn` (`TfidfVectorizer` 1–2 ngrams) or pure-Python `_pure_python_tfidf_vectors` | Corpus `EvidenceRecord.content` -> sparse/dense TF-IDF vectors -> cosine matrix | **Deterministic statistical math** (per-case corpus IDF) | Cosine similarity of shared unigrams/bigrams; exact vocabulary sensitivity | **Zero** score on true synonyms (`"payment initiated"` vs `"transfer submitted"` scores `0.0`); Tier 3 recomputes in-memory every run (no DB cache) |
| **Hybrid Correlation Scorer** | Rank cross-file record pairs | Custom Python (`correlation_service.py`) | $(E, M, T, w_E, w_M, w_T)$ -> $S \in [0,1]$ | **Deterministic formula** | Weighted sum (renormalizing $w_E, w_M$ when $T$ is absent). Transparent `score_breakdown_json` saved verbatim | Empirical weights (`0.45/0.35/0.20`), uncalibrated probabilities; capped at top 45 pairs; $O(N^2)$ loop |
| **Temporal Proximity Decay** | Score closeness of events | `math.exp(-delta_hours / 6.0)` | Two UTC datetimes -> $T \in (0,1]$ | **Deterministic decay curve** | Exponential decay (0h→1.0, 6h→0.37, 24h→0.02); explicitly `None` when undated | Uncorrelated events occurring within the same hour still score $T > 0.85$ unless filtered by $E$/$M$ (`sem_e >= 0.22` guard mitigates) |
| **Hybrid NER** | Extract people, emails, accounts, txns, IPs, amounts | Compiled Python regexes + JSON field map + optional `spaCy` (`en_core_web_sm`) | Text `[:4000]` + `structured_json` -> typed entities | **Pretrained `spaCy` + deterministic regexes** (regex-only on Vercel) | No entity confidence score; provenance recorded via `extraction_method` | `re` patterns (`[A-Z0-9-]{3,16}` after `USER`/`USERNAME`) can over-match noisy words; `spaCy` truncates text at 4,000 chars |
| **Entity Resolution Scoring** | Propose alias links across sources | `difflib.SequenceMatcher` + regex normalization | Normalized entities -> `EntityResolutionCandidate` | **Deterministic rules** (`>= 0.65` cutoff) | Heuristic constants (`0.68`–`0.96`) mapped to `LOW`/`MODERATE`/`HIGH` uncertainty | Initial+surname (`J. Smith` <-> `John Smith`) or shared account co-occurrence (`0.68+`) can propose unrelated co-mentioned people |
| **ChronoTrace & EvidenceX** | Timelines, discrepancies, 6 conflict classes | `dateutil.parser` + Python rule engines | `EvidenceRecord`s -> `TimelineEvent` & `ConsistencyFinding` | **100% deterministic rules** | Rule confidence (`0.40`/`0.85`), 45-min / inversion / affirm-vs-denial substring rules | Naive timestamps hardcode assumed `IST`; substring denial matching (`"unknown"`) can trigger false positives on legitimate placeholder fields |
| **Gap Detection, NL Search, Narrative, Readiness** | Missing records, intent parsing, Markdown summary, 0–100 readiness | Python regex, set logic, `SequenceMatcher` | DB rows -> Gaps, NL hits, Narrative, Readiness | **100% deterministic rules/templates** (zero LLM) | Transparent factor breakdowns & non-accusatory phrasing | NL Search only handles explicit regex/keyword intents; Gap `MISSING_CORROBORATION` lines 444–464 never trigger due to mismatched enum names |

---

## 7. API and Database Documentation

### 7.1 Backend REST API Endpoints (47 Endpoints Across 9 Routers)

All routes currently inject `current_user = Depends(get_current_user)` (`local-default` workspace) without HTTP token authentication.

| Router File | Method & Route | Purpose | Request Params / Body | Response Structure |
|---|---|---|---|---|
| `system.py` | `GET /api/health` | Liveness & workspace mode notice | — | `{status, service, version, workspace_mode, disclaimer}` |
| `system.py` | `GET /api/profile` | Fetch local workspace profile | — | `UserProfileResponse` |
| `system.py` | `PUT /api/profile` | Update workspace name, role, storage, theme, weights, TZ | `UserProfileUpdate` JSON | `UserProfileResponse` |
| `system.py` | `GET /api/dashboard` | DB-backed KPIs, 3 charts, attention findings, recent activity | — | `DashboardMetricsResponse` |
| `system.py` | `GET /api/search` | Global cross-entity LIKE search (`limit 5-6` per category) | Query `q` (1..200 chars) | `GlobalSearchResponse` |
| `system.py` | `GET /api/activity` | List workspace activity log | Query `limit` (1..200, def 40) | `List[ActivityEventResponse]` |
| `system.py` | `GET /api/notifications` | List workspace notifications (max 30) | — | `List[NotificationItemResponse]` |
| `system.py` | `POST /api/notifications/read` | Mark all unread notifications read | — | `{"status": "ok"}` |
| `system.py` | `POST /api/demo/load` | Ingest & analyze 8-file synthetic fraud scenario | — | Dict summary + `investigation_id` |
| `system.py` | `GET /api/settings` | Get effective correlation weights, threshold, TZ, auth flag | — | `AnalysisConfigResponse` |
| `system.py` | `PUT /api/settings` | Update profile correlation weights, threshold, TZ | `AnalysisConfigUpdate` JSON | `AnalysisConfigResponse` |
| `investigations.py` | `POST /api/investigations` | Create investigation (`201`, `409` on duplicate ID) | `InvestigationCreate` JSON | `InvestigationResponse` |
| `investigations.py` | `GET /api/investigations` | List owned investigations | Query `status` (`ACTIVE`/`ARCHIVED`) | `List[InvestigationResponse]` |
| `investigations.py` | `GET /api/investigations/{investigation_id}` | Get single investigation summary | Path `investigation_id` | `InvestigationResponse` |
| `investigations.py` | `PATCH /api/investigations/{investigation_id}` | Update title, description, notes, or archive status | `InvestigationUpdate` JSON | `InvestigationResponse` |
| `investigations.py` | `DELETE /api/investigations/{investigation_id}` | Cascade-delete investigation (`204`) | Path `investigation_id` | `204 No Content` |
| `evidence.py` | `POST /api/evidence/upload` | Multi-file upload, SHA-256 hash, extraction (`201`) | Multipart form: `investigation_id`, `storage_mode`, `cloud_paths_json`, `files[]` | `List[EvidenceFileResponse]` |
| `evidence.py` | `GET /api/evidence` | List/filter evidence files | Query `investigation_id`, `file_format`, `q` | `List[EvidenceFileResponse]` |
| `evidence.py` | `GET /api/evidence/{evidence_id}` | Get evidence metadata | Path `evidence_id` | `EvidenceFileResponse` |
| `evidence.py` | `GET /api/evidence/{evidence_id}/preview` | Get full extracted text + `EvidenceRecord` rows | Path `evidence_id` | `EvidencePreviewResponse` |
| `evidence.py` | `GET /api/evidence/{evidence_id}/download` | Stream original file bytes from `originals/` | Path `evidence_id` | `FileResponse` binary |
| `evidence.py` | `GET /api/evidence/{evidence_id}/integrity` | Recompute & compare original/working SHA-256 | Path `evidence_id` | `IntegrityCheckResponse` |
| `analysis.py` | `POST /api/analysis/{investigation_id}/run` | Run full 13-step AI/forensic pipeline (`400` if 0 files) | Optional `AnalysisRunRequest` JSON | `AnalysisRunSummary` |
| `analysis.py` | `GET /api/analysis/{investigation_id}/results` | Get entity counts, unique entities, Level 2 & 3 ECVE items | Path `investigation_id` | Dict `{entity_counts, unique_entities, correlated_findings, hypotheses}` |
| `analysis.py` | `GET /api/analysis/{investigation_id}/graph` | Build NetworkX graph nodes, edges, clusters, gap nodes | Path `investigation_id` | `GraphResponse` |
| `analysis.py` | `GET /api/analysis/{investigation_id}/search` | Search investigation records (`hybrid`/`semantic`/`entity`/`transaction`/`email`/`keyword`) | Query `q`, `mode` | `SearchResponse` |
| `timeline.py` | `GET /api/timeline/{investigation_id}` | ChronoTrace sorted UTC timeline + clustering/completeness insights | Query `source_filename`, `category`, `timestamp_status`, `entity`, `transaction_only`, `q` | `TimelineResponse` |
| `timeline.py` | `GET /api/timeline/{investigation_id}/events` | Alias returning identical `TimelineResponse` | Same as above | `TimelineResponse` |
| `consistency.py` | `GET /api/consistency/{investigation_id}` | EvidenceX findings & counts by type | Query `inconsistency_type`, `severity` | `ConsistencyResponse` |
| `consistency.py` | `GET /api/consistency/{investigation_id}/findings` | Alias returning identical `ConsistencyResponse` | Query `inconsistency_type`, `severity` | `ConsistencyResponse` |
| `verification.py` | `POST /api/verification/{finding_id}/review` | Record human decision (`ACCEPTED`/`REJECTED`/`INCONCLUSIVE`/`PENDING`) + audit log | `ReviewActionRequest` JSON | `{status, target_type, target_id, review_status, audit_id}` |
| `verification.py` | `GET /api/verification/{investigation_id}` | Get ECVE Levels 1/2/3 lists + last 50 `ReviewAuditLog`s | Query `review_status` | `VerificationOverviewResponse` |
| `intelligence.py` | `GET /api/gaps/{investigation_id}` | List 8-category gaps (auto-runs once if empty) + history | Query `category`, `resolution_status` | `EvidenceGapOverviewResponse` |
| `intelligence.py` | `POST /api/gaps/{investigation_id}/refresh` | Re-run gap detection preserving statuses & recompute readiness | Path `investigation_id` | `EvidenceGapOverviewResponse` |
| `intelligence.py` | `POST /api/gaps/{gap_id}/review` | Update gap status (`NEW`/`UNDER_REVIEW`/`EXPLAINED`/`RESOLVED`/`INCONCLUSIVE`) | `EvidenceGapReviewRequest` JSON | `EvidenceGapResponse` |
| `intelligence.py` | `GET /api/entity-resolution/{investigation_id}` | List cross-source entity resolution candidates | Query `verification_status` | `List[EntityResolutionCandidateResponse]` |
| `intelligence.py` | `POST /api/entity-resolution/{candidate_id}/review` | Confirm/reject proposed entity link + log provenance + update readiness | `EntityResolutionReviewRequest` JSON | `EntityResolutionCandidateResponse` |
| `intelligence.py` | `GET /api/provenance/{investigation_id}` | Backfill if needed, return up to 200 provenance events & integrity checks | Query `evidence_id` | `ProvenanceOverviewResponse` |
| `intelligence.py` | `POST /api/provenance/{evidence_id}/reverify` | Recompute SHA-256 & append `SHA256_REVERIFIED` provenance event | Path `evidence_id` | Integrity check result dict |
| `intelligence.py` | `GET /api/narrative/{investigation_id}` | Get (or generate) structured evidence-linked narrative | Path `investigation_id` | `InvestigationNarrativeResponse` |
| `intelligence.py` | `PUT /api/narrative/{investigation_id}` | Save edited summary & reviewer notes without touching evidence | `NarrativeUpdateRequest` JSON | `InvestigationNarrativeResponse` |
| `intelligence.py` | `POST /api/narrative/{investigation_id}/regenerate` | Rebuild narrative from latest findings (`overwrite_user_summary=True`) | Path `investigation_id` | `InvestigationNarrativeResponse` |
| `intelligence.py` | `GET /api/readiness/{investigation_id}` | Recompute & persist readiness score, level, and factor breakdown | Path `investigation_id` | `ReadinessAssessmentResponse` |
| `intelligence.py` | `GET /api/search/{investigation_id}/nl` | Execute structured regex/keyword NL investigative search | Query `q` (`min_length=2`) | `NLSearchResponse` |
| `intelligence.py` | `GET /api/verification/{investigation_id}/groups` | List reversible `FindingGroup` deduplication clusters | Path `investigation_id` | `List[FindingGroupResponse]` |
| `intelligence.py` | `POST /api/verification/groups/{group_id}/toggle` | Toggle `is_collapsed` state on a `FindingGroup` | Path `group_id` | `FindingGroupResponse` |
| `reports.py` | `POST /api/reports/{investigation_id}/generate` | Generate ReportLab A4 PDF dossier & stream download | Path `investigation_id` | `FileResponse` (`application/pdf`) |

### 7.2 Database Schema (19 SQLAlchemy Tables in `backend/app/models/entities.py`)

```mermaid
erDiagram
    UserProfile {
        string uid PK
        string workspace_name
        string storage_mode
        string theme_preference
        float weight_semantic
        float weight_entity
        float weight_temporal
        float correlation_threshold
    }
    Investigation {
        string id PK
        string owner_uid
        string title
        string status
        boolean is_demo
        datetime last_analyzed_at
    }
    EvidenceFile {
        string id PK
        string investigation_id FK
        string original_filename
        string file_format
        string sha256_hash
        string original_path
        string working_path
        string storage_mode
    }
    EvidenceRecord {
        string id PK
        string investigation_id FK
        string evidence_id FK
        int record_index
        string page_or_row
        datetime timestamp_normalized
        json embedding_json
    }
    ExtractedEntity {
        string id PK
        string investigation_id FK
        string evidence_id FK
        string record_id FK
        string entity_type
        string normalized_value
    }
    TimelineEvent {
        string id PK
        string investigation_id FK
        string evidence_id FK
        string record_id FK
        datetime normalized_timestamp
        string timestamp_status
    }
    ConsistencyFinding {
        string id PK
        string investigation_id FK
        string inconsistency_type
        string severity
        string record_a_id
        string record_b_id
    }
    ECVEFinding {
        string id PK
        string investigation_id FK
        string ecve_level
        float algorithmic_score
        string review_status
    }
    EntityResolutionCandidate {
        string id PK
        string investigation_id FK
        string candidate_key
        float similarity_score
        string verification_status
    }
    EvidenceGap {
        string id PK
        string investigation_id FK
        string gap_fingerprint
        string gap_category
        string resolution_status
    }
    Investigation ||--o{ EvidenceFile : "cascades"
    Investigation ||--o{ EvidenceRecord : "cascades"
    Investigation ||--o{ ExtractedEntity : "cascades"
    Investigation ||--o{ TimelineEvent : "cascades"
    Investigation ||--o{ ConsistencyFinding : "cascades"
    Investigation ||--o{ ECVEFinding : "cascades"
    Investigation ||--o{ ReviewAuditLog : "cascades"
    Investigation ||--o{ EntityResolutionCandidate : "cascades"
    Investigation ||--o{ EvidenceProvenanceEvent : "cascades"
    Investigation ||--o{ FindingGroup : "cascades"
    Investigation ||--o{ EvidenceGap : "cascades"
    Investigation ||--o{ GapResolutionHistory : "cascades"
    Investigation ||--o| InvestigationNarrative : "1-to-1"
    Investigation ||--o| ReadinessAssessment : "1-to-1"
    EvidenceFile ||--o{ EvidenceRecord : "cascades"
    EvidenceFile ||--o{ ExtractedEntity : "cascades"
    EvidenceFile ||--o{ EvidenceProvenanceEvent : "nullable FK"
```

- **Additional Standalone Workspace Tables:** `activity_events` (`id`, `owner_uid`, `investigation_id`, `event_type`, `title`, `target_id`, `actor_email`, `created_at`), `notifications` (`id`, `owner_uid`, `investigation_id`, `level`, `title`, `message`, `is_read`, `created_at`), and `analysis_configs` (`id=1`, global weights + `local_auth_enabled`).
- **Storage & Deletion Behavior:** Deleting an `Investigation` cascades across all 14 child SQLAlchemy relationships in DB, **but does not delete files on disk** under `uploads/originals/{inv_id}/`, `uploads/working/{inv_id}/`, or generated PDFs in `reports_output/`.

---

## 8. Security and Forensic Reliability Assessment

### 8.1 Implemented Safeguards
- **Input Validation:** Strict Pydantic v2 field types, lengths, regex `InvestigationCreate.id` validator (`alnum`, `-`, `_`), `Field(ge=0.0, le=1.0)` bounds on weights/thresholds, and `Literal[...]` enums for review statuses.
- **Upload File Security (`ingestion_service.py` & `utils/security.py`):**
  - Enforces allowlist `{.pdf, .eml, .txt, .csv, .docx}`, MIME checks, `25 MB` max size, non-empty check, and magic-byte header validation (`%PDF-`, `PK\x03\x04`, binary `\x00` scan in first 4096 bytes for text formats).
  - Path traversal prevention via `sanitize_filename()` (strips directory components via `Path.name`, regex `[A-Za-z0-9._-]+`, 180-char cap) and `resolve_safe_path()` verifying `base_resolved in target.parents`.
- **SQL Injection Protection:** SQLAlchemy ORM parameterized queries throughout; the only raw SQL in `database.py:59-69` uses static hardcoded `PRAGMA` and `ALTER TABLE` strings.
- **Evidence Isolation & Integrity:** Separates `originals/` from `working/` (`shutil.copy2`), computes SHA-256 on raw bytes, supports chunked re-verification (`POST /api/provenance/{evidence_id}/reverify`), and avoids exposing upload directories as static web routes (files served only via `FileResponse` endpoints).
- **Non-Custody Disclaimers:** Provenance API, integrity API, graph response, and PDF Section 10 explicitly state this is *not* a certified forensic acquisition or legal chain-of-custody platform.

### 8.2 Security Vulnerabilities & Forensic Reliability Gaps (Recommended Safeguards)
1. **Zero Authentication on API Endpoints:** Anyone reaching the deployment URL can read, upload, modify, analyze, or delete all investigations under `local-default`. `verify_local_access` (`security.py:71`) is unused and references missing `Settings` fields. *Recommendation:* Enforce JWT/Firebase/OIDC or API-key auth middleware before any non-local deployment.
2. **Stored File Deletion Gap & Orphaned Disk Blobs:** Deleting an investigation leaves original/working files on disk indefinitely (`investigations.py:147-164`).
3. **PDF / DOCX Zip-Bomb & Macro Risk:** `pymupdf` and `python-docx` parse uploaded archives/PDFs in-process without decompression-ratio caps or memory/CPU timeouts.
4. **No Rate Limiting, Memory Buffering Before Size Check & Path-Trust Details:** Repeated calls to `/api/analysis/{id}/run`, `/api/reports/{id}/generate`, or `/api/evidence/upload` have no rate limits; `evidence.py:75` buffers the entire `await up_file.read()` into memory before checking the 25 MB limit (`ingestion_service.py:58`); `evidence.py:165-172` streams `ev.original_path` from DB via `FileResponse` without re-checking `resolve_safe_path`; and `main.py` defines no custom global exception handler.
5. **Reproducibility Divergence Across Environments:** Local runs with `SentenceTransformer` produce fundamentally different correlation sets (`sem_e`) than Vercel runs using pure-Python TF-IDF fallback. Furthermore, deterministic IDs only apply inside `deterministic_id_scope` (demo hydration), while normal analyses assign random `uuid4` IDs (`generate_id()`).
6. **Forensic Chain-of-Custody & Timestamp Limits:** SQLite tables and `originals/` files lack cryptographic signing/WORM append-only storage (a local admin or attacker with DB/disk write access can alter hashes or `ReviewAuditLog` rows). Naive timestamps silently assume `IST` regardless of user `default_timezone` settings.

---

## 9. UI/UX Assessment

- **Visual Design (`theme.css`, `index.css`):** Cohesive **Burgundy & Copper** dark/light/system design system (`#171417` / `#292129` / `#40303A` dark surfaces with `#B77966` copper & `#D0A46F` champagne accents; warm `#F6F3F4` / `#FFFFFF` light mode) paired with distinct semantic status hues (`--status-verified`, `--status-warning`, `--status-danger`, `--status-info`). Uses `Inter` + `JetBrains Mono` with `.tabular-nums`.
- **Navigation & Architecture (`Layout.tsx`, `CommandPalette.tsx`):** Responsive collapsible sidebar (`hidden lg:block` on desktop, slide-over drawer on mobile/tablet), top bar with active case dropdown, AI pipeline trigger, notification popover, theme cycler, and `Ctrl/Cmd+K` Command Palette backed by live `GET /api/search`.
- **Visualizations:**
  - **Dashboard (`DashboardPage.tsx`):** 3 responsive Recharts (`BarChart`, donut `PieChart`, horizontal `BarChart`) driven strictly by `/api/dashboard`.
  - **Evidence Graph (`EvidenceGraphCanvas.tsx`):** `@xyflow/react` + `@dagrejs/dagre` hierarchical layout with 3 progressive exploration modes (`Focused Core`, `Clustered`, `All Nodes`), `LR`/`TB` toggle, 1-hop `Expand Neighbours`, category/confidence/source/status filtering, dashed `[GAP]` placeholders, and JSON export.
  - **ChronoTrace (`ChronoTracePage.tsx`):** Recharts stacked timeline chart + horizontal event strip + timezone comparison & 4-stage completeness grid.
- **Responsiveness & Accessibility:** Dual mobile-card / desktop-table layouts (`md:hidden` / `lg:hidden`), touch target floor (`.tm-touch` 40px below `767px`), safe-area padding, `focus-visible` outlines, and `prefers-reduced-motion` support.
- **Observed UI/UX Bugs & Unfinished Interactions:**
  - `SettingsPage.tsx:11, 24, 51-61, 128`: `displayName` is rendered read-only with no `<input>` and never sent on save; allows selecting `CLOUD` storage even when Firebase Storage isn't configured.
  - `EvidenceXPage.tsx:38-54`: Hardcodes reviewer `"Lead Investigator"` instead of `userProfile?.display_name`, skips `refreshInvestigations()`, and lacks pagination.
  - `InvestigationsPage.tsx:67-75`: Delete action has no confirmation modal, and there is no UI to edit an existing investigation's title/description/notes.
  - `ChronoTracePage.tsx:78-94`: Bar chart keys on `HH:MM UTC` only (merging different days at the same hour) and flips X-axis order when toggling sort direction.
  - `EvidenceGraphCanvas.tsx:30, 144, 233, 485`: Unused `clusters` prop, `x - 105` centering offset on `232px` nodes, `statusFilter` dropping entity nodes without status properties, and detached `a.click()` during JSON export.
  - `EvidenceViewerModal.tsx` & `Layout.tsx`: Modals/popovers lack `Escape` / outside-click close handlers; clickable `<tr>` / `<div>` cards in `DashboardPage` / `ChronoTracePage` lack keyboard `role="button"`/`onKeyDown`; some `<select>`/`<input>` controls lack accessible labels.
  - `index.html:9`: Inline SVG favicon still uses old slate/teal (`#10151D` / `#6EAAA1`).
  - Hardcoded hex colors in Recharts (`DashboardPage.tsx`, `ChronoTracePage.tsx`) and React Flow badges (`EvidenceGraphCanvas.tsx`) bypass `theme.css` variables.

---

## 10. Current Limitations and Technical Debt

1. **Critical Functionality Gaps:**
   - No backend persistence on Vercel without setting an external Postgres env var (`TRACEMIND_DB_URL`/`DATABASE_URL`/`POSTGRES_URL`); current default `/tmp/tracemind/tracemind.db` resets whenever serverless containers recycle (`config.py:11-23`).
   - Cloud Evidence Mode / Firestore sync is unusable out-of-the-box because `firestore.rules` & `storage.rules` require Firebase Auth (`request.auth != null`) while authentication was stripped from the app (`local_workspace.py`, `firebase.ts`).
2. **Architectural Weaknesses:**
   - `ownership.py` calls `ensure_vercel_demo_if_empty` inside read/review endpoints to mask stateless serverless SQLite resets, tying domain reads to demo-seeding side effects.
   - Investigation deletion does not clean up `uploads/originals/{id}`, `uploads/working/{id}`, or `reports_output/` files.
   - `verify_local_access` (`security.py:71-90`) references missing `Settings` properties (`auth_enabled`, `demo_access_token`), creating confusion alongside `AnalysisConfig.local_auth_enabled`.
3. **AI/ML Limitations:**
   - Zero semantic synonym comprehension in Vercel serverless mode (pure-Python TF-IDF scores `0.0` on `"payment initiated"` vs `"transfer submitted"`), and Tier 3 embeddings are never cached in `EvidenceRecord.embedding_json` (`embedding_service.py:143-147`).
   - Dead `gap_detection_service.py:444-464` rule checking obsolete consistency enums (`MISSING_EVIDENCE`, `UNAUTHORIZED_VS_AUTHORIZED`, `AMOUNT_MISMATCH`) + stale `"AMOUNT_MISMATCH"` check in `nl_search_service.py:103` + empty `elif` branch (`gap_detection_service.py:320-322`).
   - `UserProfile.default_timezone` is ignored by `timestamp_utils.py`, which hardcodes `"IST"` as fallback timezone.
   - `timeline_service.py:165` comment documents `> 30 minutes` while line 178 enforces `>= 45`.
4. **Performance Bottlenecks:**
   - Synchronous $O(N^2)$ pairwise correlation and entity-resolution loops run inside request threads (mitigated only by a hard `[:45]` correlation cap), and PDF generation runs synchronously in FastAPI worker threads.
5. **UI/UX & Frontend Debt:**
   - Hardcoded chart hexes, stale starter assets (`App.css`, `hero.png`), `EvidenceRepositoryPage.tsx:322` unhandled download promise, `EvidenceViewerModal.tsx` missing async cancellation guard, and `SettingsPage` non-editable operator name.
6. **Testing & Config Debt:**
   - `backend/tests/conftest.py` fails to isolate `RUNTIME_WRITABLE_DIR` / `settings.reports_dir` into `tmp_path`, causing 2 backend PDF tests to fail with `FileNotFoundError` inside the OneDrive-backed workspace.
   - Frontend Vitest suite covers only 5 mocked integration tests across 5 pages; 7 pages and `EvidenceGraphCanvas` Dagre/React Flow logic are untested.

---

## 11. Improvement Opportunities and Future Scope

### Achievable Short-Term Improvements
1. **Fix Immediate Code & Test Bugs:** Isolate `reports_dir` in `conftest.py` (or `config.py` using `RUNTIME_WRITABLE_DIR` override); align `gap_detection_service.py:444` and `nl_search_service.py:103` with `consistency_service.py` enum names (`TRANSACTION_MISMATCH`, `CONFLICTING_STATEMENTS`, `MISSING_INFORMATION`); wire `profile.default_timezone` into `reconstruct_timeline()`; delete dead `verify_local_access` / `App.css` / starter SVGs; fix `SettingsPage` `displayName` editability and `EvidenceXPage` dynamic reviewer + pagination.
2. **Production Persistence on Vercel:** Provision managed PostgreSQL (`DATABASE_URL`, already supported via `psycopg[binary]` in `requirements.txt`) + signed S3/R2/Vercel Blob storage for `originals/` and `working/` copies so uploaded evidence survives serverless cold starts.
3. **Serverless Semantic Recall Without PyTorch Bloat:** Replace or augment pure-Python TF-IDF on Vercel with a lightweight hosted embedding API call (opt-in for sanitized/non-sensitive cases), BM25 + curated forensic synonym expansion (`payment` ~ `transfer` ~ `remittance` ~ `wire`), or ONNX quantized MiniLM if bundle size permits.
4. **Cleanup & Lifecycle Hygiene:** Reconcile `firestore.rules` / `storage.rules` (either restore optional workspace authentication or remove unused Firebase packages/mirroring), and clean up disk artifacts on investigation deletion.

### High-Value Differentiators & Research Directions
1. **Cryptographically Verifiable Provenance Chain:** Hash-chain `EvidenceProvenanceEvent` and `ReviewAuditLog` entries (`prev_hash` + `entry_hash` + RFC-3161/Ed25519 signing) so tampering with SQLite logs becomes detectable.
2. **Explainable Cross-Source Coreference & Temporal Graph Reasoning:** Move beyond pairwise string similarity to graph-propagated entity belief scores, Allen's interval algebra for fuzzy/relative timestamps (`"about 15 mins after login"`), and explicit cross-document currency/DST normalization.
3. **Calibrated Confidence & Human-Calibrated Priors:** Replace heuristic constants (`0.68`, `0.85`, `0.55`) with empirically calibrated uncertainty intervals evaluated against labeled forensic benchmark datasets (M57-Patents, Digital Corpora, synthetic BEC benchmarks).
4. **Forensic Artifact Parsers & Safe Sandboxing:** Add EVTX, PCAP flow summaries, browser SQLite history, EXIF/XMP metadata extraction, and OCR (`pytesseract`/`pdf2image`) in isolated worker containers, plus hybrid local LLM (`Ollama`) narrative drafting for air-gapped sensitivity.

---

## 12. Testing and Deployment

### 12.1 Observed Test Suites & Verification Runs

| Suite | Command Used | Observed Result | Coverage & Notes |
|---|---|---|---|
| **Frontend Build** | `npm.cmd run build` (`tsc -b && vite build`) | **Passed** (`exit 0`, `2.03s`, `3321` modules) | Strict `ES2023` TypeScript (`noUnusedLocals`, `noUnusedParameters`) + Vite production bundle |
| **Frontend Linter** | `npm.cmd run lint` (`oxlint`) | **Passed** (`0 errors`, `20` pre-existing warnings) | Checks 29 files across 116 rules (`set-state-in-effect` warnings in existing pages) |
| **Frontend Tests** | `npx.cmd vitest run` | **5/5 Passed** (`App.test.tsx`) | Mocks `fetch`, `firebase`, `firestore`; tests Dashboard, Verification Centre, ChronoTrace, EvidenceX, Gap Analysis. 7 other pages & `EvidenceGraphCanvas` untested |
| **Backend Tests** | `backend\.venv\Scripts\python.exe -m pytest tests -v` | **7 Passed, 2 Failed** (`140.99s`) | Uses real `SentenceTransformer` + SQLite in `tmp_path`. **Both failures** (`test_advanced_intelligence_end_to_end_and_persistence`, `test_full_demo_pipeline_global_search_activity_and_pdf_report`) failed at `report_service.py:465` with `FileNotFoundError` writing into workspace `backend/reports_output/` (not isolated by `conftest.py`); also emitted 2 `PytestCacheWarning` `[Errno 9] Bad file descriptor` warnings. `test_quantitative_evaluation_metrics_on_synthetic_ground_truth` & all 3 `test_engines.py` tests passed |

### 12.2 Build, Startup & Environment Variables

**Local Development Startup:**
```powershell
# Backend (port 8000)
py -3.12 -m venv backend\.venv
backend\.venv\Scripts\python.exe -m pip install -r backend\requirements.txt       # lean mode
# Optional full ML + pytest:
backend\.venv\Scripts\python.exe -m pip install -r backend\requirements-full.txt
backend\.venv\Scripts\python.exe -m uvicorn app.main:app --app-dir backend --reload --port 8000

# Frontend (port 5173, proxies /api -> http://127.0.0.1:8000)
cd frontend
npm.cmd install
npm.cmd run dev
```

**Environment Variable Names Only (No Values Exposed):**
- **Backend (`backend/.env` / Vercel):** `TRACEMIND_APP_NAME`, `TRACEMIND_ENV`, `TRACEMIND_DB_URL`, `DATABASE_URL`, `POSTGRES_URL`, `TRACEMIND_UPLOAD_DIR`, `TRACEMIND_MAX_FILE_SIZE_MB`, `TRACEMIND_CORS_ORIGINS`, `TRACEMIND_EMBEDDING_MODEL`, `TRACEMIND_SPACY_MODEL`, `TRACEMIND_WEIGHT_SEMANTIC`, `TRACEMIND_WEIGHT_ENTITY`, `TRACEMIND_WEIGHT_TEMPORAL`, `TRACEMIND_CORRELATION_THRESHOLD`, `VERCEL`, `VERCEL_URL`, `VERCEL_BRANCH_URL`, `VERCEL_PROJECT_PRODUCTION_URL`
- **Frontend (`frontend/.env`):** `VITE_API_BASE`, `VITE_FIREBASE_API_KEY`, `VITE_FIREBASE_PROJECT_ID`, `VITE_FIREBASE_STORAGE_BUCKET`, `VITE_FIREBASE_APP_ID`

### 12.3 Deployment Configuration & Live Status
- **Vercel Multi-Service (`vercel.json`):** Routes `/api/(.*)` -> `backend` (`framework: "fastapi"`, `entrypoint: "app.main:app"`) and `/(.*)` -> `frontend` (`framework: "vite"`, SPA rewrite `/(.*) -> /index.html`).
- **Bundle Control:** `backend/.vercelignore` excludes `.venv/`, `tests/`, `uploads/`, `reports_output/`, `*.db`, `.env`; `backend/requirements.txt` excludes `torch`/`sentence-transformers`/`spacy`/`scikit-learn` to remain below Vercel's 500 MB Python Lambda ceiling.
- **External Dependencies:** HuggingFace Hub (only on first cold download of `all-MiniLM-L6-v2` in full local mode), Google Fonts (`Inter`, `JetBrains Mono` in `frontend/index.html`), Vercel Web Analytics (`/_vercel/insights/script.js` & `/_vercel/insights/view`, verified HTTP `200` in production on `dpl_21pxcXjfL2uHD4YoHES2uqHawrwE`), and optional Firebase SDK.

---

## 13. Repository File Reference

| Path | Responsibility | Module Relationships | Status / Criticality |
|---|---|---|---|
| `vercel.json` | Vercel multi-service & SPA routing config | Routes public traffic to `frontend/` & `backend/` | Active / **Critical** |
| `backend/app/main.py` | FastAPI app factory, CORS, lifespan, 9 routers | Entrypoint for `uvicorn` & Vercel `app.main:app` | Active / **Critical** |
| `backend/app/config.py` | Pydantic settings, DB URL & Vercel `/tmp` path resolution | Imported across database, ingestion, ML, reports | Active / **Critical** |
| `backend/app/database.py` | SQLAlchemy engine, SQLite `PRAGMA foreign_keys=ON`, `ALTER` migrations | Provides `get_db`, `Base`, `ensure_runtime_initialized` | Active / **Critical** |
| `backend/app/models/entities.py` | 19 ORM tables & cascade definitions | Core persistence schema | Active / **Critical** |
| `backend/app/schemas/schemas.py` | Pydantic v2 request/response contracts & validators | Shared across all 9 `api/*.py` routers | Active / **Critical** |
| `backend/app/auth/local_workspace.py` | Injects `local-default` `WorkspaceUser` & ensures `UserProfile` | Dependency for all API endpoints | Active / **Critical** |
| `backend/app/auth/ownership.py` | Owner filtering & Vercel cold-start demo hydration | Used by all investigation/evidence routes | Active / **Critical** |
| `backend/app/utils/security.py` | Deterministic/UUID IDs, path safety, sanitization, dead `verify_local_access` | Used by ingestion, reports, entities | Active (`verify_local_access` dead) / High |
| `backend/app/api/*.py` (9 files) | 47 REST endpoints (`system`, `investigations`, `evidence`, `analysis`, `timeline`, `consistency`, `verification`, `intelligence`, `reports`) | Calls services & returns Pydantic schemas | Active / **Critical** |
| `backend/app/services/ingestion_service.py` | Upload validation, SHA-256, `originals/` vs `working/` split | Calls `extraction_service`, `provenance_service` | Active / **Critical** |
| `backend/app/services/extraction_service.py` | Parsers for PDF, EML, TXT, CSV, DOCX | Outputs `EvidenceRecord` candidates | Active / High |
| `backend/app/services/entity_service.py` | 7 regexes + structured fields + optional `spaCy` + `compute_entity_similarity` | Feeds `analysis_orchestrator` & `correlation_service` | Active / High |
| `backend/app/services/embedding_service.py` | 3-tier embeddings (SentenceTransformer -> sklearn TF-IDF -> pure-Python TF-IDF) | Feeds `correlation_service` & `nl_search_service` | Active / **Critical** |
| `backend/app/services/correlation_service.py` | Hybrid $S$ scoring, record search, NetworkX multi-graph builder | Core of Engine 1 & Graph UI | Active / **Critical** |
| `backend/app/services/timestamp_utils.py` & `timeline_service.py` | ChronoTrace UTC parsing, event classification, `>=45`m/inversion flags, clusters | Core of Engine 2 & Readiness/Gaps | Active / High |
| `backend/app/services/consistency_service.py` | EvidenceX 6 deterministic contradiction rules | Core of Engine 3 & ECVE Level 3 | Active / High |
| `backend/app/services/verification_service.py` & `deduplication_service.py` | ECVE 3-tier findings, audit logs, reversible `FindingGroup`s | Core of Verification Centre | Active / High |
| `backend/app/services/entity_resolution_service.py` | Cross-source candidate identity link proposals | Feeds Graph, ER tab, Gaps, Readiness | Active / High |
| `backend/app/services/gap_detection_service.py` | 8-category gap detection + SHA-1 fingerprint preservation | Feeds Gap Analysis, Graph placeholders, Readiness | Active (1 dead rule) / **Critical** |
| `backend/app/services/narrative_service.py`, `nl_search_service.py`, `readiness_service.py`, `provenance_service.py`, `integrity_service.py`, `report_service.py`, `demo_service.py`, `activity_service.py` | Narrative generation, regex NL search, readiness scoring, provenance & SHA-256 checks, ReportLab PDF export, 8-file demo hydration, activity feed | Orchestrated via `analysis_orchestrator.py` & API routes | Active / High |
| `frontend/src/App.tsx` | Providers, lazy-loaded 12-route router, `<Analytics />` | Entry component mounted by `main.tsx` | Active / **Critical** |
| `frontend/src/api/client.ts` & `types/api.ts` | Typed `/api/*` `fetch` + Blob client & TS contracts | Used by all pages & `WorkspaceContext` | Active / **Critical** |
| `frontend/src/context/WorkspaceContext.tsx` & `contexts/ThemeContext.tsx` | Workspace profile/case/toast/Cmd+K state & Dark/Light/System theme engine | Consumed across Layout & all 12 pages | Active / **Critical** |
| `frontend/src/styles/theme.css` & `index.css` | Central Burgundy & Copper CSS custom properties & responsive/a11y rules | Global styling layer | Active / High |
| `frontend/src/components/*.tsx` (6 files) | `Layout`, `CommandPalette`, `EvidenceGraphCanvas` (React Flow + Dagre), `EvidenceViewerModal`, `PaginationBar`, `StatusBadge` | Shared UI & graph visualization | Active / **Critical** |
| `frontend/src/pages/*.tsx` (12 files) | Full investigative UI modules | 1:1 with sidebar routes | Active / **Critical** |
| `frontend/src/services/firebase.ts` & `firestore.ts`, `firestore.rules`, `storage.rules` | Optional write-only Firebase sync helpers & auth-gated rules | Partially wired; blocked by missing Firebase Auth | Broken mirror if configured / Low |
| `backend/tests/*` & `frontend/src/test/App.test.tsx` | 9 Pytest tests & 5 Vitest tests | Automated verification | Active (2 Pytest report-path failures) / High |
| `frontend/src/App.css`, `frontend/src/assets/*`, `frontend/public/*` | Leftover Vite template files & unused icons | Never imported by active app | Unused / Safe to prune |
