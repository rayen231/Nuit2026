# DocAgent

**A multi-agent document-intelligence app: agents analyse your documents, prove what they find, and *propose* corrections — you decide what gets applied.**

> ## 🚀 Live website: **[https://docagent-web-omega.vercel.app](https://docagent-web-omega.vercel.app)**
>
> Open it and the guided tour starts by itself (skip with *Passer*). API and interactive docs: [docagent-api-eight.vercel.app/docs](https://docagent-api-eight.vercel.app/docs).
> Free-tier models: if an answer is slow, a provider quota may be pausing the agents.

[![DocAgent demo — click to watch](docs/demo/poster.png)](docs/demo/docagent-demo.webm)

▶ **[Watch the 4-minute demo video](docs/demo/docagent-demo.webm)** (WebM, recorded on the real app with real models; GitHub plays it on the file page).

---

## Table of contents

1. [What it does](#1-what-it-does)
2. [Quick start](#2-quick-start-install--run)
3. [Architecture](#3-architecture)
4. [Document model and processing pipeline](#4-document-model-and-processing-pipeline)
5. [The multi-agent system](#5-the-multi-agent-system)
6. [How the agents communicate (interaction walkthrough)](#6-how-the-agents-communicate)
7. [Human approval, versions and safety invariants](#7-human-approval-versions-and-safety-invariants)
8. [API reference](#8-api-reference)
9. [Frontend and UX](#9-frontend-and-ux)
10. [Testing and live verification](#10-testing-and-live-verification)
11. [Project structure](#11-project-structure)
12. [Design decisions, limits and roadmap](#12-design-decisions-limits-and-roadmap)

---

## 1. What it does

DocAgent takes documents in, lets you talk to an **orchestrator** in natural language, and returns **evidence-backed findings** and **reviewable change proposals**. Nothing is ever modified without an explicit human approval.

| Area | Capabilities |
|---|---|
| **Textual documents** (PDF, DOCX, TXT, Markdown) | Structure extraction with page numbers and stable element IDs, grammar/clarity/structure review, contradiction and completeness checks, paragraph rewrites with 2–3 alternatives, new-section proposals. |
| **Structured data** (CSV, TSV, XLSX) | One-call deterministic audit (missing values, duplicates, invalid emails, mixed date formats, impossible ages, negative amounts, outliers, inconsistent categories), cell-level and row-level proposals. Large data is processed by pandas, never pasted into an LLM. |
| **Forms** (JSON forms, fillable PDF/AcroForm) | Required + conditional + type + constraint + cross-field validation, explains *why* a field is missing, **never invents data** (server-side guard), export to JSON or back into the original PDF. |
| **Visual / multimodal** (scans, images, charts) | OCR + description via Gemini vision, per-region confidence with a "needs human check" flag, tables recovered, embedded images in PDF/DOCX described, image attachments in the chat. Images are read-only. |
| **Cross-document** | Deterministic fact extraction (amounts, counts, dates) and matching between documents (e.g. a report vs. its budget spreadsheet), conflicts reported with verbatim quotes from **both** files. |
| **Multi-agent orchestration** | Planner chooses *direct / single agent / parallel / sequential / hybrid*; specialists run in parallel (cap 3); an **independent reviewer on a different provider** checks every finding and proposal. |
| **Review & approval** | Word-level diffs, alternatives, fact-preservation flags, evidence locations, regenerate, manual edit, approve, apply, batch apply, stale-version protection. |
| **History** | Immutable versions, version diff, restore (creates a *new* version), exports (DOCX, PDF, MD, TXT, CSV, XLSX, JSON, filled PDF form), append-only audit log. |
| **Quality framework** | 8 explicit dimensions (completeness, clarity, consistency, accuracy, structure, language, formatting, relevance) — each explained by findings or marked *not assessed*; **no invented scores**. |
| **UX** | Slim icon rail, one compact header, light/dark themes, inline proposals in the chat, single-action lock, live agent view, guided tour that starts on first visit. |

---

## 2. Quick start (install & run)

### Prerequisites

| Tool | Version | Notes |
|---|---|---|
| [uv](https://docs.astral.sh/uv/) | recent | manages Python 3.12 and the backend venv for you |
| Node.js | ≥ 20 (tested on 24) | for the frontend |
| [pnpm](https://pnpm.io/) | ≥ 9 | `npm i -g pnpm` |
| An LLM key | **at least one of** Google AI Studio (Gemini) **or** Groq | free tiers work; having **both** enables fallback and cross-provider review |

No Docker, database server, Redis or object storage is needed: data lives in SQLite and local files.

### Install

```bash
git clone https://github.com/rayen231/Nuit2026.git
cd Nuit2026

# 1. API keys
cp .env.example .env
#    edit .env:  GOOGLE_API_KEY=...   GROQ_API_KEY=...

# 2. Backend dependencies (creates backend/.venv with Python 3.12)
cd backend && uv sync && cd ..

# 3. Frontend dependencies
cd frontend && pnpm install && cd ..
```

### Run

Two terminals:

```bash
# terminal 1 — backend (http://localhost:8000, docs at /docs)
cd backend && uv run uvicorn app.main:app --reload

# terminal 2 — frontend (http://localhost:5173)
cd frontend && pnpm dev
```

Open **http://localhost:5173**. On the very first visit the guided tour starts by itself and prepares a sample report + budget; skip it with *Passer* / `Esc` (the **?** button reopens it).

### Configuration

| What | Where | Details |
|---|---|---|
| API keys | `.env` | `GOOGLE_API_KEY`, `GROQ_API_KEY` (either or both). `MAX_CONCURRENT_LLM_CALLS` (default 3), `MAX_UPLOAD_BYTES`, `DATA_DIR` are optional overrides. |
| Models | `models.yaml` | Logical roles → provider/model with optional fallback. **Change models here only**, never in code. |
| Data | `./data/` (git-ignored) | `docagent.sqlite` + original files, extracted versions, assets, exports. Delete it to reset. |
| CORS | `cors_origins` in `backend/app/config.py` | defaults to the Vite dev server |

`models.yaml` (excerpt): authors run on Gemini with Groq as automatic fallback, and the **`verification` role is reversed** so the reviewer is on the *other* provider.

```yaml
roles:
  orchestrator:  {primary: {provider: google_genai, model: gemini-2.5-flash}, fallback: {provider: groq, model: openai/gpt-oss-120b}}
  verification:  {primary: {provider: groq, model: openai/gpt-oss-120b},      fallback: {provider: google_genai, model: gemini-2.5-flash}}
  vision:        {primary: {provider: google_genai, model: gemini-2.5-flash}}
```

> The model ids are starting defaults for free tiers. Use whatever your keys can access. A role whose provider key is missing is skipped automatically.

### Useful commands

```bash
cd backend
uv run pytest -q                                   # 166 tests, no network (scripted fake models)
uv run ruff check .                                # lint
uv run python scripts/make_fixtures.py             # regenerate the French demo documents in ../fixtures
uv run python scripts/ping_model.py [role]         # one real model call (add --force-fallback to test Groq fallback)
uv run python scripts/live_agent_check.py          # real tool-calling agent on each provider
uv run python scripts/live_task_check.py rapport_projet.pdf budget_projet.xlsx -m "Compare le rapport et le budget"
#   ^ full live run on a temporary server + data dir, prints findings, proposals, reviews

cd ../frontend
pnpm build && pnpm lint                            # type-check + build + lint
```

A guided scenario for presenting the app is in [docs/DEMO.md](docs/DEMO.md); sample files are in [`fixtures/`](fixtures/).

---

## 3. Architecture

DocAgent is a **modular monolith**: one FastAPI process, one React app, SQLite and local files. The boundaries are clean enough to split later (see [§12](#12-design-decisions-limits-and-roadmap)).

```mermaid
flowchart TB
    subgraph FE["Frontend — React + Vite"]
        UI["Assistant (chat + inline proposals)<br/>Document viewer · History<br/>Details drawer · Guided tour"]
    end

    subgraph BE["Backend — FastAPI (single process)"]
        API["REST + SSE API"]
        TM["Task manager<br/>lifecycle · cancel · turn lease"]
        DOCS["Documents service<br/>upload · versions · assets"]
        PROP["Proposal service<br/>validate · approve · apply · audit"]
        EXEC["Patch executor<br/>(pure functions — the ONLY writer)"]
        FIND["Findings service<br/>evidence verification · dedupe"]
        EVT["Event hub<br/>persist-then-stream (seq)"]
    end

    subgraph INT["intelligence/ — agents (LangGraph)"]
        ORCH["Orchestrator graph<br/>plan → route → fan-out → review → respond"]
        AG["Specialist agents<br/>textual · quality · consistency · completeness<br/>structured_data · forms · visual · cross_document"]
        REV["Independent reviewer"]
        RT["Hardened agent runtime<br/>retry · validation · trimming · budgets"]
        TOOLS["Typed tools (read-only + propose_*)"]
        SK["Skills (SKILL.md)"]
    end

    subgraph ENG["document_engine/ — deterministic, no LLM"]
        EXT["Extractors: PDF · DOCX · TXT/MD · CSV/XLSX<br/>JSON/AcroForm · image/scan"]
        CAN["Canonical document model<br/>stable element IDs · source refs"]
        FACT["Fact engine · form rules · fact-preservation"]
    end

    subgraph LLM["Model providers"]
        G["Gemini (primary, vision)"]
        Q["Groq (fallback + reviewer)"]
    end

    DB[("SQLite<br/>+ local files")]

    UI <-->|"HTTP · Server-Sent Events"| API
    API --> TM --> ORCH
    API --> DOCS & PROP & FIND
    ORCH --> AG & REV
    AG --> RT --> TOOLS
    AG -.loads on demand.-> SK
    RT <--> G & Q
    TOOLS --> FIND & PROP
    TOOLS -->|read| CAN
    DOCS --> EXT --> CAN
    PROP --> EXEC --> DB
    TM & FIND & PROP & DOCS --> DB
    TM --> EVT --> API
```

**Key principle — the agents never hold the pen.** Agents read documents through typed read-only tools and can only *create proposals*. The only code that changes a document is the **patch executor**, and it runs only after a human approval, inside a transaction, creating a new immutable version.

### Backend modules (`backend/app/`)

| Module | Responsibility |
|---|---|
| `api/` | FastAPI routers (documents, proposals, tasks/findings/quality, exports, attachments), SSE endpoint |
| `documents/` | upload pipeline, version store (v0 = initial extraction), asset storage, restore + diff |
| `proposals/` | proposal contract (Pydantic), deterministic validators, approval lifecycle, executor, regeneration, manual edit |
| `findings/` | evidence-verified findings, cross-agent deduplication/merge |
| `tasks/` | task lifecycle, event persistence and SSE hub, deps wiring for the orchestrator |
| `llm/` | provider routing (`models.yaml`), `ModelChain` (retry/fallback/cooldown/streaming), error classification |
| `quality/`, `facts/`, `exports/`, `vision.py`, `db.py` | quality dimensions, persisted facts, renderers, vision calls, SQLite access (WAL, serialised writer) |

### Storage

SQLite (WAL, one serialised writer with `BEGIN IMMEDIATE` and jittered retry) + files under `data/`.

| Table | Purpose |
|---|---|
| `documents`, `document_versions` | documents and **immutable** versions (JSON canonical content + checksum) |
| `proposals`, `proposal_alternatives`, `approvals`, `applied_changes` | the proposal lifecycle; approvals carry a one-time token |
| `findings`, `document_facts` | evidence-verified findings; extracted facts traceable to source elements |
| `tasks`, `task_events` | chat tasks and agent child-tasks; persisted event log with sequence numbers |
| `chat_messages`, `attachments`, `exports`, `idempotency` | chat memory per document, attached images, export records, request de-duplication |
| `audit_log` | **append-only** (SQLite triggers abort UPDATE/DELETE) |

---

## 4. Document model and processing pipeline

Every format is normalised into one **canonical document**: an ordered list of *elements* with **stable IDs** (`e0001`…, never reused), a section parent, and a source reference (page, locator).

```mermaid
flowchart LR
    U["Upload"] --> V["Validate<br/>size · magic bytes"]
    V --> D["Detect format + family<br/>(content, not extension)"]
    D --> X{"Extract"}
    X -->|"PDF / DOCX / TXT / MD"| T["heading · paragraph<br/>list_item · table · image"]
    X -->|"CSV / TSV / XLSX"| S["heading + table<br/>(row 0 = header)"]
    X -->|"JSON / AcroForm"| F["field elements<br/>(name · type · required · value)"]
    X -->|"image / scanned PDF"| I["image placeholder"]
    I --> VIS["Gemini vision<br/>OCR regions + confidence<br/>description"]
    T & S & F & VIS --> C["Canonical document → v0<br/>original file stored untouched"]
```

Element types: `heading · paragraph · list_item · table · field · image`. Families are **not** file extensions: a PDF can be textual, a form, or a scan; a fillable PDF is classified *forms* first and *textual* second.

Deterministic code does the arithmetic, schema/type/date validation, duplicate detection, exact text replacement and fact-preservation checks. LLMs do semantic understanding, ambiguity detection, rewriting and explanation.

---

## 5. The multi-agent system

### 5.1 Orchestrator (one LangGraph)

```mermaid
flowchart TD
    START(("User request")) --> PLAN["plan<br/>LLM planner → structured Plan<br/>+ deterministic guardrails"]
    PLAN -->|"direct"| DIRECT["direct<br/>orchestrator answers with read-only tools<br/>(no sub-agent)"]
    PLAN -->|"single_agent / sequential"| SEQ["sequential<br/>one specialist after another"]
    PLAN -->|"parallel / hybrid"| FAN["fan-out with Send<br/>max 3 concurrent"]
    FAN --> W1["worker: quality"] & W2["worker: consistency"] & W3["worker: completeness"]
    SEQ --> REVIEW
    W1 & W2 & W3 --> REVIEW["review<br/>independent agent, other provider"]
    REVIEW --> RESP["respond<br/>unified answer + counts"]
    DIRECT --> RESP
    RESP --> END(("Answer + findings + proposals"))
```

The planner returns a typed `Plan`; the guardrails then **cap tasks (4)**, drop agents that aren't eligible for the document families, deduplicate, force `direct` for trivial requests ("combien de pages ?"), downgrade a one-task "parallel" plan, and fall back to a deterministic plan if the LLM output is invalid (one bounded retry first).

| Strategy | When | Example |
|---|---|---|
| `direct` | simple lookup | "Combien de pages fait ce document ?" |
| `single_agent` | one specialist suffices | "Corrige l'introduction", "Audite ce CSV" |
| `parallel` | independent aspects of a complex audit | "Fais un audit complet" → quality ‖ consistency ‖ completeness |
| `sequential` / `hybrid` | dependent steps / mixed | multi-document workflows |
| cross-document | ≥ 2 documents selected ("Comparer avec") | report vs budget → `cross_document` agent |

### 5.2 Agent registry

Agent selection is **data-driven** (`intelligence/registry.py`): identity, description, families, capabilities, **tool allowlist**, skill categories, model role, limits, quality dimensions covered. The orchestrator never hardcodes agent names.

| Agent | Families | Role | Tools (allowlist) |
|---|---|---|---|
| `textual_document` | textual | analyse + improve text | document read tools · `report_finding` · `propose_replace_paragraph` / `insert_section` / `delete_section` |
| `quality` | textual | clarity, language, structure, formatting | read tools · `report_finding` · `propose_replace_paragraph` |
| `consistency` | textual | contradictions, totals that don't add up | read tools (incl. `sum_table_column`) · `report_finding` |
| `completeness` | textual | missing sections/information | read tools · `report_finding` · `propose_insert_section` |
| `structured_data` | structured_data | data quality | `audit_dataset` · `inspect_*` · `query_dataset` · `report_finding` · `propose_cell_changes` / `propose_delete_rows` |
| `forms` | forms | validate forms, never invent data | `inspect_form` · `validate_form_fields` · `report_finding` · `propose_field_changes` |
| `visual` | visual | OCR quality, figures | `list_images` · `get_ocr_confidence` · `ask_about_image` · `report_finding` |
| `cross_document` | all, **needs ≥ 2 docs** | compare documents | `list_documents` · `read_*_x` · `compare_extracted_facts` · `verify_cross_document_references` · `report_cross_finding` · `propose_replace_in_document` / `propose_cells_in_document` |
| `reviewer` | all | independent review | read-only tools only (on the **other provider**) |
| `direct` | all | simple answers | read-only tools |

**No agent has a write tool.** The allowlist is enforced by construction (tools not in the list are never bound) and verified by a test that scans every agent's tool names for `apply/write/overwrite/save/approve/execute`.

### 5.3 Tools, skills, strategies

| Concept | What it is | Where |
|---|---|---|
| **Agent** | an execution identity with responsibilities | `intelligence/registry.py` |
| **Strategy** | the workflow used to solve a task (direct / single / parallel …) | `intelligence/orchestrator.py` |
| **Tool** | a typed operation: read, deterministic analysis, or `propose_*` | `intelligence/tools/` |
| **Skill** | reusable knowledge in a read-only `SKILL.md` (frontmatter + body) | `intelligence/skills/` |

Skills use **progressive disclosure**: the system prompt lists only `name: description`; the agent calls `view_skill(name)` when it needs the full instructions. Gating by the calling agent's tools applies at both index and view time. Agents can never write skills. Shipped skills: evidence-based analysis, fact preservation, change proposals, quality assessment, semantic consistency, missing information, cross-document comparison, report analysis, CSV analysis, data cleaning, duplicate detection, form analysis, required fields, conditional validation, field completion, OCR analysis, layout understanding, table extraction.

### 5.4 The hardened agent runtime

Each agent is a small LangGraph (`prepare → model → tools → …`) built for **weaker, free-tier models**. Ideas were studied from the Hermes agent (see [docs/HERMES-NOTES.md](docs/HERMES-NOTES.md)) and re-implemented natively.

| Concern | Mechanism |
|---|---|
| Provider errors | `classify_error` → retry / fallback / compress / abort; jittered backoff honouring `Retry-After`; daily-quota 429 → immediate fallback; per-model **cooldown** until reset |
| Fallback | `ModelChain`: Gemini → Groq (or reverse for the reviewer); concurrency capped per call (not per runnable) so **token streaming keeps working** |
| Tool-call robustness | name repair + "did you mean", duplicate-id fix, schema-guided argument coercion, refusal of missing arguments *before* running ("The tool was NOT invoked"), truncated/malformed JSON handling, mixed valid/invalid batches, identical-call dedupe, every call id always answered, strike counter |
| Malformed tool calls (e.g. Groq's pseudo-tool `json`) | classified as a format error → retry the same turn with tools disabled on the **same** provider |
| Context | `pre_model_hook` trimming: stub old tool results first (never touches call arguments), summarise the middle only if still over budget, never split a tool-call group |
| Budgets | iteration + wall-clock caps, a wrap-up notice at 80 %, a forced final answer, empty-reply ladder, cooperative cancellation |
| Structured output | per-agent Pydantic output schema (fenced ```json block) with **exactly one** validation retry, then raw text + `schema_valid:false` |
| Propose-only | circuit breaker: after 3 consecutive invalid `propose_*`/`report_finding` calls the tool answers "STOP" |

Limits: delegation depth 2 (orchestrator → specialist; specialists never delegate), ≤ 3 concurrent sub-agents, ≤ 4 tasks per plan, 14–22 iterations and 240–300 s per agent, ≤ 20 findings and 20 proposals per review.

### 5.5 Independent review

After the specialists finish, a **reviewer on a different provider** re-reads each finding's evidence and each proposal (original vs. recommended alternative + the backend's deterministic fact-check) and returns `supported | needs_attention | unsupported` with a one-sentence reason. Verdicts are stored on the items and shown as badges. Independence is **recorded as a fact** (`independent: true/false`): if the reviewer had to fall back to the authors' provider (e.g. quota), the UI says *"même fournisseur"* instead of pretending.

---

## 6. How the agents communicate

Agents don't talk to each other directly. They exchange **typed messages through the orchestrator and the backend services**: a structured plan, task envelopes, validated outputs, findings and proposals. Everything observable is emitted as an ordered event stream.

### 6.1 Interaction walkthrough — "audit complet"

```mermaid
sequenceDiagram
    autonumber
    actor U as User
    participant UI as React UI
    participant API as FastAPI
    participant TM as Task manager
    participant O as Orchestrator
    participant A as Agents (quality ‖ consistency ‖ completeness)
    participant R as Reviewer (other provider)
    participant S as Findings / Proposal services
    participant DB as SQLite

    U->>UI: "Fais un audit complet de ce rapport"
    UI->>API: POST /tasks {document_id, message}
    API->>TM: create task (turn lease: one running task per document)
    TM-->>UI: 202 + task id
    UI->>API: GET /tasks/{id}/events (SSE, Last-Event-ID replay)
    TM->>O: run(message, documents, history)
    O->>O: plan → Plan{strategy: parallel, tasks:[quality, consistency, completeness]}
    O-->>UI: event plan_created
    par fan-out (cap 3)
        O->>A: task envelope = goal + context (no parent history)
        A->>A: tools: get_document_info, read_section, search_document, sum_table_column…
        A->>S: report_finding(evidence: element_id + verbatim quote)
        S->>S: verify quote ⊂ element text · dedupe/merge with other agents
        S->>DB: INSERT finding
        A->>S: propose_replace_paragraph(element_id, alternatives)
        S->>S: read ORIGINAL from the document · fact-preservation check
        S->>DB: INSERT proposal (pending_review)
        A-->>O: AgentReport {summary} (validated JSON)
        O-->>UI: events agent_started · tool_called · finding_created · proposal_created
    end
    O->>R: all findings + proposals of this task
    R->>R: re-read evidence with read-only tools
    R-->>O: verdicts (supported / needs_attention / unsupported)
    O->>S: save_review(item, verdict, reviewer, independent)
    O-->>UI: event review_result
    O->>O: respond → unified answer (synthesis over agent reports)
    TM-->>UI: event task_completed {answer, proposal_ids, finding_ids}
    UI->>U: answer + inline proposals to approve
```

### 6.2 Message contracts

| Message | Between | Shape |
|---|---|---|
| **Plan** | planner → graph | `{strategy, complexity, rationale, tasks:[{agent, goal, document_ids}]}` |
| **Task envelope** | orchestrator → agent | first user message = `CONTEXT: document ids/names/versions…` + `TASK: goal` + output contract. The child knows nothing of the conversation. |
| **AgentReport** | agent → orchestrator | `{summary, open_questions}` (Pydantic-validated, one retry) |
| **Finding** | agent → findings service | `{finding_type, severity, dimension, description, evidence:[{document_id?, element_id, quote}]}` — quotes are verified verbatim server-side; invented evidence is rejected with a message the agent can fix |
| **Proposal** | agent → proposal service | `{operation, target, alternatives[], rationale, evidence[]}` — the **original value is always read from the document by the backend**, never trusted from the model |
| **Review verdict** | reviewer → orchestrator | `[{id, verdict, reason}]` |
| **Events** | backend → UI | `{event, task_id, ts, seq, …payload}` |

Event vocabulary: `task_started · status · plan_created · agent_started · tool_called · tool_result · finding_created · proposal_created · review_result · agent_completed · task_completed | task_failed | task_cancelled` plus live-only `message_delta`. Events are **persisted first, then streamed** (SSE `id: <seq>`), so a page refresh replays them via `Last-Event-ID`; slow consumers are detached and can reconnect.

### 6.3 Cross-document collaboration

With two or more documents selected, the orchestrator may use the `cross_document` agent. It first calls the **deterministic** `compare_extracted_facts` (labelled amounts/counts/dates matched by label similarity; best match by closest value), verifies the important conflicts by reading both source elements, and reports each real conflict with `report_cross_finding` (evidence from *both* documents, each quote verified against its own document). Proposals can target either document with the right base version. The finding is visible from both documents.

---

## 7. Human approval, versions and safety invariants

```mermaid
stateDiagram-v2
    [*] --> pending_review: agent creates a proposal
    pending_review --> approved: user approves one alternative
    pending_review --> rejected: user rejects
    pending_review --> cancelled: replaced by a manual edit
    pending_review --> pending_review: regenerate adds alternatives
    approved --> applied: apply creates a new immutable version
    approved --> failed: target changed or invalid
    approved --> rejected: user changes their mind
    applied --> [*]
    rejected --> [*]
```

Rules around the transitions: the proposal is validated when created and its original value is read from the document by the backend; destructive operations need `confirm=true` to be approved; an approval carries a one-time token that is consumed on apply; the base version must equal the current version (an explicit *rebase* is allowed only if the target is unchanged).

**Invariants (each covered by tests):**

1. No document change without an **approved** proposal; agents have **no write tools**.
2. A proposal applies only if its **base version equals the current version** — otherwise it is refused (never silently overwritten). *Rebase* is an explicit user action, refused if the target changed.
3. An approval is **consumed once**; apply requests are idempotent via `Idempotency-Key`.
4. Every change creates a **new immutable version**; restoring an old version also creates a new one.
5. Document text is **data, never instructions** (prompt-injection text is reported, not obeyed).
6. Agents **never invent** missing facts: form fills require a non-empty source field (also enforced by the backend); evidence quotes are verified verbatim.
7. Images and form fields are **read-only** for text edits; destructive operations need explicit confirmation.
8. The **audit log is append-only** (database triggers).

**Proposal contract** — all agents, all families, one schema:

| Operation | Target | Used by |
|---|---|---|
| `replace_paragraph` | element id | text agents |
| `insert_section` / `delete_section` | after-element / heading id (subtree) | completeness, text agents |
| `change_cells` | table element + `{row, col, value}` | dataset, cross-document |
| `delete_rows` | table element + row numbers (header protected) | dataset |
| `set_form_field` | field element | forms |
| `set_metadata` | `title` / `language` | manual |

Deterministic validation on every alternative: schema validity, and a **fact-preservation check** flagging numbers, dates and names that disappeared from or were introduced into the rewrite (flagged, not hidden). Batch apply orders cell edits before row deletions and detects conflicts per cell/row.

---

## 8. API reference

Interactive docs at **http://localhost:8000/docs** (OpenAPI). Summary:

| Group | Endpoints |
|---|---|
| Documents | `POST /documents/upload` · `GET /documents` · `GET /documents/{id}` · `GET …/structure[?version=]` · `GET …/versions` · `GET …/versions/{n}` · `POST …/versions/{n}/restore` · `GET …/diff?a=&b=` · `GET …/assets/{element_id}` · `GET …/facts` |
| Tasks | `POST /tasks` (`document_id`, `message`, `document_ids[]`, `attachment_ids[]`, `Idempotency-Key`) · `GET /tasks/{id}` · `GET …/agents` · `POST …/cancel` · `GET …/events` (SSE) · `GET /documents/{id}/tasks` · `GET /documents/{id}/chat` |
| Findings | `GET /documents/{id}/findings` · `GET /findings/{id}` · `PATCH /findings/{id}/status` · `GET /documents/{id}/quality` |
| Proposals | `GET /documents/{id}/proposals` · `GET /proposals/{id}` · `POST …/approve` · `…/reject` · `…/apply` · `…/regenerate` · `…/manual-edit` · `POST /documents/{id}/proposals/apply` (batch) |
| Exports & attachments | `POST /documents/{id}/exports` · `GET /exports/{id}/download` · `POST /documents/{id}/attachments` · `GET /attachments/{id}` |
| Audit | `GET /documents/{id}/audit` |

Export formats: `docx · pdf · md · txt` (text), `csv · xlsx · pdf` (data), `json · pdf` (forms; the PDF is the **original form with values written into its fields**).

---

## 9. Frontend and UX

React 19 + Vite + TypeScript, no UI framework (hand-written design tokens, light/dark).

* **Slim icon rail** (expandable) with the documents, import, theme and help. One **compact header**: title, segmented tabs (*Assistant · Document · Historique*), a progress strip with the single *next action*, and a **Détails** drawer for the full list of findings (with the quality grid) and proposals.
* **Assistant**: chat with live status ("agent « consistency » démarre…"), a collapsible execution panel (plan, parallel agents, tool calls, findings, review), and **proposals inline under the answer** — compare, choose an option, approve, reject, regenerate, edit by hand, apply, batch apply.
* **One action at a time**: while an approve/apply/regenerate runs, every other action is disabled and only the clicked button shows a spinner; no blocking loaders, errors and successes appear as toasts.
* **Document viewer** (outline, search, tables, form fields, images with OCR badges), **History** (versions, diff, restore, exports, audit).
* **Guided tour** that starts automatically on the first visit (welcome → spotlight steps, optional real sample analysis), skippable, remembered, reopenable with **?**.

---

## 10. Testing and live verification

* **166 backend tests** (`uv run pytest -q`) run offline with scripted fake models: approval invariants, stale/rebase/idempotency, append-only audit, extractors, validators, executor, the agent runtime's every recovery path (rate limit → fallback, truncated JSON, unknown tool, empty reply, budget wrap-up, context overflow, cancellation), parallel fan-out with a concurrency cap, deduplication races, independent review, forms, visual (fake vision), cross-document, exports/restore/diff.
* **Live scripts** (real models, temporary server): `live_agent_check.py`, `live_task_check.py` — used to verify every agent family end to end.
* The agents are verified by what they *produce* (verified evidence, proposals pending, document untouched), not by whether they "answered".

---

## 11. Project structure

```
.
├── backend/
│   ├── app/                  # FastAPI application (api, documents, proposals, findings, tasks, llm, quality, facts, exports)
│   ├── document_engine/      # deterministic extraction, canonical model, facts, form rules, vision schema (no LLM)
│   ├── intelligence/         # registry, orchestrator, runtime (agent loop/tools/context), tools/, skills/ (SKILL.md)
│   ├── scripts/              # fixtures generator, model pings, live checks
│   └── tests/                # 166 tests + fake models
├── frontend/                 # React app (components, hooks, design system in styles.css)
├── fixtures/                 # French demo documents (reports with planted problems, CSV, forms, scans, chart)
├── docs/
│   ├── PLAN.md               # decisions, stages, deviations
│   ├── HERMES-NOTES.md       # design notes from studying the Hermes agent
│   ├── DEMO.md               # presentation script
│   └── demo/                 # demo video + poster
├── models.yaml               # logical role → provider/model routing
└── .env.example
```

---

## 12. Design decisions, limits and roadmap

**Deliberate scope choices** (built for a fast-delivery showcase; see [docs/PLAN.md](docs/PLAN.md)): single user (no auth/organisations), SQLite + local files instead of Postgres/MinIO/Redis/Docker, plain LangChain tools instead of MCP servers, keyword (not vector) retrieval for cross-document search, and the "evidence verification" agent realised as deterministic evidence checks plus the independent reviewer.

**Known limits**
* Vision confidence is **self-reported by the model** and tends to be optimistic — treat "needs human check" as a hint, not a guarantee.
* Label-based fact matching can pair unrelated numbers; the cross-document agent verifies each pair before reporting it.
* Free-tier quotas can force the reviewer onto the authors' provider; the UI labels that case ("même fournisseur").
* The demo recording is WebM (Playwright's bundled encoder cannot write MP4).

**Natural next steps**: authentication and per-organisation isolation (the data model already routes everything through services), Postgres + object storage, MCP wrappers around the tools, embeddings-based retrieval for large collections, and an evaluation dataset with measured finding precision/recall.

---

*Built for the Nuit de l'Info 2026. The agent-runtime hardening (error classification, tool-call repair, context trimming, replayable event streams) was designed after studying the open-source [Hermes agent](https://github.com/NousResearch/hermes-agent) (MIT); no Hermes code is included.*
