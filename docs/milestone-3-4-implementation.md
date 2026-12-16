# DEFECTIQ — Milestones 1–4 Technical Documentation & Project Report

## 1. Project Objectives & Problem Statement

Modern software repositories accumulate tens of thousands of historical defect reports, stack traces, and resolution threads. When new defects arrive, engineering teams spend significant manual effort triaging severity, isolating failure frames from noisy logs, checking for duplicates, and identifying prior fixes.

**DEFECTIQ** is a local-first AI Software Defect Intelligence platform built on the Eclipse JDT historical corpus. Its objectives across Milestones 1–4 are:
- **Milestone 1**: Provide structured bug intake, multi-format evidence extraction (`.txt`, `.log`, `.csv`, `.pdf`, `.docx`), persistent storage, and semantic RAG indexing into Qdrant using `sentence-transformers/all-MiniLM-L6-v2` (384-dim cosine similarity).
- **Milestone 2**: Orchestrate parallel **Triage** and **Log Analysis** agents in LangGraph with deterministic expert fallbacks and optional Google Gemini enhancement.
- **Milestone 3**: Complete downstream diagnosis via **Duplicate Detection**, **Root Cause Synthesis**, and **Remediation Planning**, and present structured findings in the Analysis Results UI.
- **Milestone 4**: Provide filterable **Defect Pattern Analytics** backed by real submission data, semantic clustering, and a **human-approved Knowledge Base Growth** workflow.

## 2. System Architecture & Technology Stack

- **Frontend**: React 19 + Vite, `lucide-react`, `recharts` (`frontend/src/App.jsx` and `frontend/src/components/*`).
- **Backend API**: FastAPI (`backend/app/main.py`) with Pydantic v2 validation (`backend/app/schemas.py`).
- **Orchestration**: LangGraph `StateGraph` (`backend/app/orchestrator.py`).
- **Relational Database**: SQLAlchemy 2.0 (`backend/app/models.py`, `backend/app/db.py`), configured for PostgreSQL (`postgresql+psycopg://...`) with SQLite (`sqlite:///./defectiq.db`) as an explicit local-development fallback.
- **Vector Store & Embeddings**: Qdrant (embedded local or remote URL) + `sentence-transformers/all-MiniLM-L6-v2` (`backend/app/knowledge.py`).
- **LLM Integration**: Google Gemini via `google-genai` SDK (`backend/app/gemini_service.py`), configurable via `GEMINI_API_KEY`, `GEMINI_MODEL`, and `GEMINI_TIMEOUT_SECONDS`.

### LangGraph Execution Flow

```text
input_normalization
   ├──▶ triage_agent (parallel)
   └──▶ log_analysis_agent (parallel)
          │
          ▼
   structured_output_merge
          │
          ▼
   historical_retrieval (Qdrant semantic search)
          │
          ▼
   duplicate_detection (configurable similarity thresholds)
          │
          ▼
   root_cause_agent (evidence-backed hypothesis + confidence)
          │
          ▼
   remediation_agent (exception-aware actions + regression checklist)
          │
          ▼
         END
```

Every stage records timing (`duration_ms`), status, output summary, and errors in the `agent_executions` table.

## 3. Agent Responsibilities & Milestone 3 Implementation

1. **Input Normalization (`normalize_input_node`)**: Sanitizes and combines title, description, expected/actual behavior, and logs.
2. **Triage Agent (`triage_agent.py`)**: Classifies severity (`Critical`, `High`, `Medium`, `Low`), priority (`P1`–`P4`), and component (`Core`, `UI`, `Debug`, `Text`, `APT`) using deterministic regex signatures and optional Gemini grounded reasoning.
3. **Log Analysis Agent (`log_agent.py`)**: Extracts primary exception headers (including `Exception`, `Error`, `Throwable`, `Fault`, and `AbortCompilation`), `Caused by:` chains, stack frames, and top application failure points. Explicitly returns `insufficient_log_evidence` when no logs are supplied and `malformed_logs` when unstructured text has no error markers.
4. **Historical Retrieval (`historical_retrieval_node`)**: Queries Qdrant using a combined title + description + exception + failure-point query, consolidating chunks by `source_id`.
5. **Duplicate Detection (`duplicate_detection_node`)**: Ranks candidates using configurable thresholds (`DUPLICATE_SIMILARITY_THRESHOLD=0.80`, `RELATED_SIMILARITY_THRESHOLD=0.45`), distinguishing `likely_duplicate`, `related_context`, and `unrelated`.
6. **Root Cause Agent (`root_cause_node`)**: Synthesizes an evidence-backed hypothesis distinguishing observed facts from inferred hypotheses, attaches supporting evidence and confidence, and returns an explicit insufficient-evidence response when neither logs nor historical matches are adequate.
7. **Remediation Agent (`remediation_node`)**: Generates exception-specific remediation steps (e.g., `OutOfMemoryError`, `NullPointerException`, `ArrayIndexOutOfBoundsException`, `SQLTimeoutException`), incorporates confirmed KB fixes or historical `FIXED` resolutions, marks recommendations as requiring developer verification, and outputs a regression validation checklist.

## 4. Milestone 4 Implementation: Analytics & Knowledge Base Growth

### Defect Pattern Analytics (`GET /api/analytics/defect-patterns`)
- Aggregates persisted `completed` and `partial` submissions from the relational database.
- Supports live filtering by `component`, `severity`, `priority`, `exception_type` (substring), `date_from`, and `date_to` (inclusive end-of-day for `YYYY-MM-DD`).
- Computes component, severity, priority, exception distributions, recurring `component · exception_type` patterns, common root causes, monthly volume, and greedy cosine-similarity semantic clusters (threshold `0.78`, capped at the latest 250 matching records).

### Knowledge Base Growth (`POST /api/knowledge/growth/approve/{submission_id}`, `GET /api/knowledge/growth`)
- Requires explicit human confirmation (`confirmed: true`) and completed submission status.
- Validates `root_cause`, `resolution`, and `confirmed_fix` (minimum 12 characters each).
- Embeds the approved record with `all-MiniLM-L6-v2` and upserts into the existing Qdrant collection using a deterministic UUIDv5 (`defectiq-confirmed:{source_id}`), making retries idempotent without overwriting existing historical JDT records.
- Rolls back database changes safely if Qdrant indexing fails, preventing inconsistent approval/indexing states.

## 5. Database & Vector Schemas

- **Relational Tables**: `bug_submissions`, `uploaded_files`, `agent_executions`, `triage_results`, `log_analysis_results`, `historical_defect_references`, `final_analysis_results`, `ingestion_jobs`, `confirmed_resolutions`, plus legacy `analyses` and `defects`.
- **Qdrant Collection**: `eclipse_jdt_defects` (384-dimensional cosine vectors). Historical chunks use `uuid5(..., "eclipse-jdt:{source_id}:{chunk_index}")`; approved platform resolutions use `uuid5(..., "defectiq-confirmed:{source_id}")`.

## 6. API Overview

- `GET /api/health` — Database, Qdrant, dataset, and Gemini configuration status.
- `POST /api/gemini/verify` — Explicit operator-triggered Gemini credential and model availability check.
- `GET /api/overview` — Dashboard KPIs and live severity telemetry.
- `POST /api/uploads` — Upload and extract text from `.txt`, `.log`, `.csv`, `.pdf`, `.docx`.
- `POST /api/bugs` & `POST /api/analyses/{id}/run` — Submit defect and execute LangGraph workflow.
- `GET /api/submissions` & `GET /api/submissions/{id}` — List and inspect full structured findings.
- `GET /api/submissions/{id}/agents` — Inspect per-agent execution audit trail.
- `GET /api/knowledge/stats`, `POST /api/knowledge/search`, `POST /api/knowledge/ingest` — RAG management and search.
- `GET /api/analytics/defect-patterns` — Filterable Milestone 4 analytics.
- `POST /api/knowledge/growth/approve/{submission_id}` & `GET /api/knowledge/growth` — Human-approved KB growth.

## 7. Installation & Local Execution

### Backend
```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env
# Edit .env with DATABASE_URL (PostgreSQL or sqlite:///./defectiq.db) and GEMINI_API_KEY
python run.py
```

### Frontend
```powershell
cd frontend
npm install
npm run dev
```

## 8. Evaluation & Observed Test Results

- **Backend Automated Suite (`python -m pytest -v`)**: 10/10 passed (`tests/test_api_and_agents.py` + `tests/test_milestones_3_and_4.py`) using SQLite and mocked/offline Gemini for deterministic unit testing.
  - Covered: 5 synthetic E2E bug scenarios (`OutOfMemoryError`, `NullPointerException`, `ArrayIndexOutOfBoundsException`, `AbortCompilation`, `SQLTimeoutException`), missing/malformed logs, validation errors, Gemini/Qdrant failure resilience, KB growth approval/idempotency/retrieval, and analytics filters.
- **Frontend Production Build (`npm run build`)**: Passed (1,952 modules transformed, built in 1.22s).
- **Live Gemini Integration Check (`POST /api/gemini/verify` + E2E run)**:
  - `POST /api/gemini/verify` returned `configured: True, connected: True, model: 'gemini-3.8-flash', model_available: True`.
  - During the live `generateContent` call, `gemini-3.8-flash` returned `503 UNAVAILABLE` (high demand) and `ReadTimeout` at the configured 20s timeout; the workflow cleanly fell back to deterministic agents and returned `HTTP 200 completed` with per-agent latencies logged (`input_normalization`: 0.0 ms, `log_analysis_agent`: 1650.93 ms, `triage_agent`: 20085.06 ms, `structured_output_merge`: 0.01 ms, `historical_retrieval`: 1207.82 ms, `duplicate_detection`: 0.02 ms, `root_cause_agent`: 20075.71 ms, `remediation_agent`: 0.03 ms).

## 9. Known Limitations & Future Enhancements

- **PostgreSQL Service**: Not running locally in the verification environment; tests ran against the documented SQLite configuration (`DATABASE_URL=sqlite:///./defectiq.db`).
- **PDF Extraction (`pymupdf`)**: `mupdf` was not installed in the local Python environment; `.txt`, `.log`, `.csv`, and `.docx` extraction work, while `.pdf` upload requires `pip install pymupdf`.
- **Full 5.94 GB JDT Dataset**: Intentionally not re-ingested or bundled; Qdrant was verified with embedded storage and newly approved KB growth records.
- **Future Enhancements**: Add authentication/RBAC for human KB approval, async worker queues for long-running analyses, and multi-model Gemini fallback when a specific model returns 503.
