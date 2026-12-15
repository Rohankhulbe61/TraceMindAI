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
- **Investigation Narrative Builder & Readiness Assessment:** Source-cited, editable investigative summary separating Observed Facts, Algorithmic Correlations, Hypotheses, and Unresolved Gaps, paired with a quantitative readiness score (`Ready for review`, `Review recommended`, `Significant evidence gaps`).
- **Finding Deduplication Groups:** Reversible clustering of overlapping ECVE and EvidenceX findings while preserving all original finding IDs.
- **Burgundy & Copper Responsive UI:** Desktop, laptop, tablet, and mobile layouts (`320px` to `1440px+`) with Dark/Light/System themes, collapsible mobile navigation drawer, horizontal ChronoTrace sequence strip, command palette (`Ctrl+K`), and ReportLab PDF dossier export.

---

## 4. Architecture Overview

TraceMind AI follows a decoupled client-server architecture:

1. **Frontend (`frontend/`):** React 19 + TypeScript + Vite SPA styled with a centralized CSS-variable design system (`theme.css`), interactive React Flow + Dagre graph visualization, Recharts analytics, and responsive Tailwind CSS layouts. Communicates with the backend via `/api/*` REST endpoints (proxied through Vite during local development).
2. **Backend (`backend/`):** FastAPI application powered by SQLAlchemy ORM + SQLite (`tracemind.db`), multi-format parsing (`PyMuPDF`, `python-docx`, RFC-822 email parser, CSV/TXT), hybrid spaCy + regex NER, Sentence Transformers / TF-IDF semantic similarity, NetworkX graph serialization, and ReportLab PDF generation.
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

- **Backend:** Python 3.12, FastAPI, Uvicorn, SQLAlchemy 2, Pydantic v2, PyMuPDF (`fitz`), python-docx, pandas, NetworkX, scikit-learn, NumPy, spaCy (`en_core_web_sm`), sentence-transformers (`all-MiniLM-L6-v2`), ReportLab, Pytest.
- **Frontend:** React 19, TypeScript, Vite 8, React Router 7, Tailwind CSS v4, `@xyflow/react`, `@dagrejs/dagre`, Recharts, Framer Motion, Lucide React, Vitest + Testing Library.
- **Database & Rules:** SQLite (local workspace persistence) with optional `firestore.rules` / `storage.rules` templates for Firebase extensions.

---

## 8. Project Directory Structure

```text
TraceMindAI/
├── backend/
│   ├── app/
│   │   ├── api/                 # REST endpoints (analysis, evidence, gaps/ER/narrative, timeline, reports, etc.)
│   │   ├── auth/                # Local workspace provider & ownership helpers
│   │   ├── models/              # SQLAlchemy ORM models
│   │   ├── schemas/             # Pydantic v2 request/response schemas
│   │   ├── services/            # Core engines (TraceMind Core, ChronoTrace, EvidenceX, ECVE, Gaps, ER, Narrative, PDF)
│   │   ├── utils/               # Security, ID generation, path sanitization
│   │   ├── config.py
│   │   ├── database.py
│   │   └── main.py
│   ├── sample_data/             # Synthetic multi-source demonstration files
│   ├── tests/                   # Pytest API, engine, and quantitative evaluation tests
│   ├── .env.example
│   └── requirements.txt
├── frontend/
│   ├── src/
│   │   ├── api/                 # Typed API client
│   │   ├── components/          # Layout, EvidenceGraphCanvas, CommandPalette, EvidenceViewerModal, StatusBadge
│   │   ├── context/             # Workspace & Theme state providers
│   │   ├── pages/               # Dashboard, Investigations, Evidence, Intelligence, ChronoTrace, EvidenceX, Gaps, Verification, Narrative, Provenance, Reports, Settings
│   │   ├── styles/              # Burgundy & Copper CSS variables (theme.css)
│   │   ├── test/                # Vitest integration tests
│   │   ├── types/               # TypeScript API definitions
│   │   └── App.tsx
│   ├── .env.example
│   ├── package.json
│   └── vite.config.ts
├── firestore.rules
├── storage.rules
├── .gitignore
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
- **Frontend (`frontend/.env`):** `VITE_API_BASE` (optional; blank uses Vite's `/api` proxy to `http://127.0.0.1:8000`) and optional `VITE_FIREBASE_*` keys if cloud sync is enabled.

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
- Optical character recognition (OCR) pipeline for scanned PDFs and image attachments.
- Configurable PDF dossier templates and digital signature verification support.

---

## 12. Contributors & Maintainer

- **Repository Maintainer:** [@Rohankhulbe61](https://github.com/Rohankhulbe61)
- **Repository Contributor:** [@jainnsparsh](https://github.com/jainnsparsh)
- Developed for **Surakshit Bharat Innovation Challenge 2026** (BPR&D – CDTI Ghaziabad & Amity University Uttar Pradesh).
