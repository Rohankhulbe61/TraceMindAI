# TraceMind AI

**"Connect the Evidence. Reconstruct the Incident. Verify the Truth."**

> **Full Title:** An Integrated Explainable AI Framework for Cross-Source Digital Evidence Correlation, Cybercrime Timeline Reconstruction and Evidence Consistency Analysis.
>
> **Event Context:** Developed for the Surakshit Bharat Innovation Challenge 2026, organised by BPR&D – Central Detective Training Institute, Ghaziabad, in association with Amity University Uttar Pradesh.

> **Prototype & Security Notice:** TraceMind AI is an investigative assistance prototype running a local investigator workspace backed by FastAPI and SQLite. It is **not** a certified legal forensic acquisition or judicial chain-of-custody platform. Algorithmic correlation scores reflect textual, entity, and temporal overlap only and must never be treated as probabilities of guilt, tampering, or factual truth. Before exposing on any shared or public network, place it behind authenticated access control.

---

## 1. Project Overview

TraceMind AI helps cybercrime investigators analyze fragmented multi-source digital evidence—spanning emails, chat logs, system/authentication logs, transaction ledgers, PDF reports, and Word documents—within a unified explainable workspace. Every correlation, timeline event, inconsistency flag, entity resolution candidate, narrative point, and evidence gap preserves direct citations back to source files and record locations.

---

## 2. Problem Statement

During digital investigations, critical evidence is fragmented across heterogeneous files, formats, and unaligned timezones. Manually linking entities across sources, reconstructing coherent timelines, spotting contradictions or missing records, and maintaining transparent review trails is slow and error-prone. TraceMind AI automates cross-source signal discovery while keeping investigators explicitly in the decision loop.

---

## 3. Core Features

- **Cross-Source Correlation & Hierarchical Relationship Graph:** Interactive `@dagrejs/dagre` + React Flow graph featuring Focused Core, Clustered, and All-Nodes views, neighbor expansion, relationship/source/status/confidence filtering, missing-evidence placeholder nodes, and JSON export.
- **Intelligent Entity Resolution:** Proposes candidate cross-source identity links across emails, chats, logs, transactions, and documents with similarity scores, matching attributes, and uncertainty notes. Entities are never auto-merged on name similarity alone and require explicit human confirmation or rejection.
- **Evidence Gap Detection (8 Categories):** Reproducible rule, entity-graph, and timeline checks identifying `MISSING_REFERENCED_RECORD`, `MISSING_TRANSACTION_CONFIRMATION`, `MISSING_SUPPORTING_COMMUNICATION`, `INCOMPLETE_EVENT_SEQUENCE`, `UNRESOLVED_ENTITY_REFERENCE`, `MISSING_TIMESTAMP`, `MISSING_SOURCE_INFORMATION`, and `MISSING_CORROBORATION` with non-accusatory phrasing and preserved review history.
- **Natural Language Investigation Search:** Translates plain-English forensic questions into structured and hybrid searches scoped to the active investigation across records, gaps, timeline events, and entity links.
- **Evidence Provenance & History:** Application-level log tracking upload, SHA-256 recording, isolated working-copy creation, extraction, analysis, human review, on-demand SHA-256 re-verification, and report generation (with explicit non-custody disclaimer).
- **Image OCR:** Scanned PDFs, JPEGs, and PNGs can be transcribed into source-linked records with reviewable text and coordinates. The Azure backend runs the OCR queue automatically; see [OCR setup](backend/EVIDENCE_EXTENSIONS.md) for local configuration and limits.
- **Investigation Narrative Builder & Readiness Assessment:** Source-cited, editable investigative summary separating Observed Facts, Algorithmic Correlations, Hypotheses, and Unresolved Gaps, paired with a quantitative readiness score (`Ready for review`, `Review recommended`, `Significant evidence gaps`).
- **Finding Deduplication Groups:** Reversible clustering of overlapping ECVE and EvidenceX findings while preserving all original finding IDs.
- **Responsive Glassmorphism UI:** Desktop, laptop, tablet, and mobile layouts (`320px` to `1440px+`) with Dark (frosted-white smoked glass over obsidian `#090909`), Light (Smoky Mauve Stone `#B9ADAC` canvas, plum-taupe frosted sidebar `#817373`, and frosted ivory glass panels), and System themes, collapsible mobile navigation drawer, horizontal ChronoTrace sequence strip, global frosted search palette (`Ctrl+K`), interactive graph hover bubbles/tooltips, and ReportLab PDF dossier export.

---

## 4. Architecture Overview

TraceMind AI follows a decoupled client-server architecture:

1. **Frontend (`frontend/`):** React 19 + TypeScript + Vite SPA styled with a centralized CSS-variable glassmorphism design system (`theme.css` + `index.css`), interactive React Flow + Dagre graph visualization, Recharts analytics, Framer Motion route transitions, and responsive Tailwind CSS layouts. Communicates with the backend via `/api/*` REST endpoints (proxied through Vite during local development, routed via `vercel.json` in production).
2. **Backend (`backend/`):** FastAPI application powered by SQLAlchemy ORM + SQLite (`tracemind.db` in WAL mode locally; `/tmp/tracemind/tracemind.db` or configured Postgres via `TRACEMIND_DB_URL` / `DATABASE_URL` / `POSTGRES_URL` in production), multi-format parsing (`PyMuPDF`, `python-docx`, RFC-822 email parser, CSV/TXT), hybrid spaCy + regex NER, Sentence Transformers / pure-Python TF-IDF semantic similarity, NetworkX graph serialization, and ReportLab PDF generation.
3. **Immutable Evidence Handling:** Uploaded bytes are hashed (SHA-256) and stored separately in `uploads/originals/` while extraction and analysis run solely against `uploads/working/`.

---

## 5. Three Specialized Intelligence Engines

### 1. TraceMind Core (Cross-Source Evidence Correlation)
Computes hybrid cross-source similarity scores combining semantic embedding cosine similarity ($E$), exact/fuzzy entity overlap ($M$), and temporal proximity ($T$):

$$S = w_E \cdot E + w_M \cdot M + w_T \cdot T \quad (\text{defaults: } w_E=0.45,\ w_M=0.35,\ w_T=0.20)$$

When timestamps are absent, weights renormalize transparently over available signals rather than silently penalizing undated records.

### 2. ChronoTrace (AI-Assisted Incident Timeline Reconstruction)
Extracts dated and undated actions, preserves original timestamps verbatim alongside UTC-normalized timestamps, detects chronological inversions/divergences across sources, clusters temporally close events, compares timezones, and evaluates 4-stage workflow completeness.

### 3. EvidenceX (Explainable Consistency Analysis)
Compares related records across sources to flag amount mismatches, timestamp discrepancies, entity contradictions, conflicting authorization claims, and missing corroboration with side-by-side source comparisons.

---

## 6. ECVE Verification Framework

The **Evidence Confidence & Verification Engine (ECVE)** separates every output into three epistemic tiers:

1. **Level 1 — Observed Facts:** Directly extracted records and identifiers with no inference.
2. **Level 2 — Correlated Findings:** Cross-source algorithmic matches with score breakdowns and uncertainty indicators.
3. **Level 3 — Investigative Hypotheses:** Synthesized review prompts derived from inconsistencies or multi-file clusters.

Investigators review items as `ACCEPTED`, `REJECTED`, or `INCONCLUSIVE` with notes recorded in an immutable `ReviewAuditLog`.

---

## 7. Technology Stack

- **Backend:** Python 3.12, FastAPI, Uvicorn, SQLAlchemy 2, Pydantic v2, PyMuPDF (`fitz`), python-docx, NetworkX, python-dateutil, ReportLab. Full local AI/testing environment adds scikit-learn, NumPy, spaCy (`en_core_web_sm`), sentence-transformers (`all-MiniLM-L6-v2`), Pytest, and HTTPX.
- **Frontend:** React 19, TypeScript, Vite 8, React Router 7, Tailwind CSS v4, `@xyflow/react`, `@dagrejs/dagre`, Recharts, Framer Motion, Lucide React, `@vercel/analytics`, Vitest + Testing Library.
- **Database & Deployment:** SQLite (local WAL workspace persistence, or Postgres via `TRACEMIND_DB_URL` / `DATABASE_URL` / `POSTGRES_URL`) deployed via Vercel Multi-Service (`vercel.json`: `/api/(.*)` -> `backend`, `/(.*)` -> `frontend`).

---

## 8. Project Directory Structure

```text
TraceMindAI/
├── backend/
│   ├── app/
│   │   ├── api/                 # REST endpoints (analysis, consistency, evidence, intelligence, investigations, reports, system, timeline, verification)
│   │   ├── auth/                # Local workspace provider & ownership helpers
│   │   ├── models/              # SQLAlchemy ORM models
│   │   ├── schemas/             # Pydantic v2 request/response schemas
│   │   ├── services/            # Core engines, AI models/fallbacks, provenance, ingestion, PDF reports
│   │   ├── utils/               # Security, ID generation, path sanitization
│   │   ├── config.py
│   │   ├── database.py
│   │   └── main.py
│   ├── sample_data/             # Synthetic multi-source demonstration files
│   ├── tests/                   # Pytest API, engine, AI module, and advanced intelligence tests
│   ├── .env.example
│   ├── .vercelignore
│   ├── requirements.txt         # Lean production runtime (Vercel)
│   └── requirements-full.txt    # Full local ML & test stack
├── frontend/
│   ├── src/
│   │   ├── api/                 # Typed REST API client
│   │   ├── components/          # Layout, EvidenceGraphCanvas, GlassSearchPalette, analytics/, graph/, GlassUI, StatusBadge
│   │   ├── context/             # Workspace state provider
│   │   ├── contexts/            # Theme state provider (Dark / Light / System)
│   │   ├── pages/               # Dashboard, Investigations, Evidence, Intelligence, ChronoTrace, EvidenceX, Verification, Gaps, Narrative, Provenance, Reports, Settings
│   │   ├── styles/              # Centralized theme CSS variables (theme.css)
│   │   ├── test/                # Vitest integration tests
│   │   ├── types/               # TypeScript API definitions
│   │   └── App.tsx
│   ├── .env.example
│   ├── package.json
│   └── vite.config.ts
├── .gitignore
├── vercel.json
└── README.md
```

---

## 9. Installation & Local Setup

### Prerequisites
- Python 3.12+
- Node.js 20+ (`npm`)

### Environment Variable Configuration
Copy the example environment files if you wish to customize defaults:

```powershell
Copy-Item backend\.env.example backend\.env
Copy-Item frontend\.env.example frontend\.env
```

- **Backend (`backend/.env`):** `TRACEMIND_DB_URL`, `TRACEMIND_UPLOAD_DIR`, `TRACEMIND_MAX_FILE_SIZE_MB`, `TRACEMIND_CORS_ORIGINS`, `TRACEMIND_EMBEDDING_MODEL`, `TRACEMIND_SPACY_MODEL`, `TRACEMIND_WEIGHT_SEMANTIC`, `TRACEMIND_WEIGHT_ENTITY`, `TRACEMIND_WEIGHT_TEMPORAL`, `TRACEMIND_CORRELATION_THRESHOLD`.
- **Frontend (`frontend/.env`):** `VITE_API_BASE` (optional; blank uses Vite's `/api` proxy to `http://127.0.0.1:8000` locally and same-origin `/api` routes on Vercel).

### Backend Setup & Run
```powershell
py -3.12 -m venv backend\.venv
# Lean runtime (also used for Vercel deployments; uses pure-Python TF-IDF + regex NER):
backend\.venv\Scripts\python.exe -m pip install -r backend\requirements.txt
# Optional full ML & test dependencies (SentenceTransformer, spaCy, scikit-learn, pytest):
backend\.venv\Scripts\python.exe -m pip install -r backend\requirements-full.txt
backend\.venv\Scripts\python.exe -m spacy download en_core_web_sm

cd backend
.\.venv\Scripts\python.exe -u -m uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

### Frontend Setup & Run
```powershell
cd frontend
npm.cmd install
npm.cmd run dev -- --port 5173
```

Open `http://localhost:5173` in your browser. Click **Explore Demo Investigation** or create a new investigation and upload evidence files.

---

## 10. Running Tests

### Backend Tests & Quantitative Synthetic Evaluation
```powershell
cd backend
.\.venv\Scripts\python.exe -m pytest -v -s
```

### Frontend TypeScript Build & Vitest Suite
```powershell
cd frontend
npm.cmd run build
npx.cmd vitest run
```

---

## 11. Future Development Roadmap

- Multi-user authentication and role-based access control (RBAC) for shared investigative teams.
- Pluggable connectors for enterprise SIEMs, cloud mail archives, and forensic disk image extractors.
- Configurable PDF dossier templates and digital signature verification support.

---

## 12. Contributors & Maintainer

- **Lead Developer & System Architect:** [@Rohankhulbe61](https://github.com/Rohankhulbe61)
- And with lovely team of : 
-  [@Samaira Jain](https://github.com/hacksamaira)
-  [@Aditya Bansal](https://github.com/Adityabansal2211)
-  [@Jatin Singh](https://github.com/JatinSingh-7)
-  [@MridulGupta](https://github.com/mridulgupta7700-svg)

- Developed for **Surakshit Bharat Innovation Challenge 2026** (BPR&D – CDTI Ghaziabad & Amity University Uttar Pradesh)

## Audio and video transcription

The authenticated workspace includes background transcription, playback, editing and export. See [the installation and deployment guide](backend/TRANSCRIPTION.md) for FFmpeg, model and optional speaker identification setup.

## Face Search on the website

Sign in as an approved investigator, open an investigation you own, and select **Face Search**. Select a query JPEG or PNG, then select up to 20 authorized reference photos in the same form. Choose JPEG or PNG files with ordinary filenames. The browser assigns temporary IDs and shows the mapping before search. To group photos of the same person, use `SYN-P00001.jpg` and `SYN-P00001_2.jpg`. The audit uses the submitted IDs and filenames. Each image must be at most 10 MB and 16 megapixels. The combined limit is 25 MB.

Select **Search reference photos**. Only the selected references are compared. Unreadable references and those without exactly one face are skipped. Results show up to five possible matches for human review at cosine similarity 0.363 or above. A group query uses the best score across all detected faces. A score is not proof of identity.

The Azure image includes checksum-verified YuNet and SFace models. Uploaded files are processed for the request only. The database audit records the investigation, officer ID, time, query SHA-256, success and candidates. Deleting the investigation removes those records. Guests cannot search.

## Local face search (optional)

Run these PowerShell commands from the repository root with the backend virtual environment set up.

```powershell
Set-Location backend
.\.venv\Scripts\python.exe -m pip install -r requirements-face.txt
New-Item -ItemType Directory -Force face_models, police_photos
$zoo = 'https://media.githubusercontent.com/media/opencv/opencv_zoo/main/models'
curl.exe -fL "$zoo/face_detection_yunet/face_detection_yunet_2023mar.onnx" -o face_models/face_detection_yunet_2023mar.onnx
curl.exe -fL "$zoo/face_recognition_sface/face_recognition_sface_2021dec.onnx" -o face_models/face_recognition_sface_2021dec.onnx
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Use a single worker on a trusted workstation without an external reverse proxy. All approved investigators on the workstation share one reference directory. Place synthetic single-face JPEGs such as `SYN-P00000.jpg` and `SYN-P00000_2.jpg` in `backend/police_photos`. Restrict access to this directory and `backend/face_search_log.csv` using local file permissions.

Run the frontend locally with its default development proxy or a loopback API origin. Sign in, select an investigation you own, and open **Face Search**. The service scans the directory on every query. It logs UTC time, investigator UID, query SHA-256 and returned candidates. The log does not include the case ID. Review possible matches manually. Cosine similarity is not a probability or an identification.

To exercise real inference in the API test, set `$env:TM_TEST_PHOTO` to the absolute path of a synthetic single-face JPEG and run `.\.venv\Scripts\python.exe -m pytest tests/test_face_search.py -q` from `backend`.
