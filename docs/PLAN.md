# DocAgent — Build Plan (Nuit de l'Info 2026 showcase)

Derived from the master spec, trimmed for a fast-delivery showcase. The focus is the AI backend; the website exists to demonstrate the agents.

## 0. Working rules (apply to every stage)

1. **Each stage = multiple small commits** (one logical change per commit, working tree green at each commit).
2. **Each stage ends with a push** to the remote.
3. **After pushing, stop and ask the user to verify** the stage (with a short "how to verify" checklist). **Do not start the next stage until the user confirms.**
4. Stages 7–9 are skippable; stage 4 is the minimum viable demo, stage 6 the target.
5. Never break the invariants in section 3 at any stage.

## 1. Decisions (settled)

| Area | Decision |
|---|---|
| Product | Showcase demo, speed over scalability. No auth, orgs or tenancy (`tenant_id` dropped). |
| Theme / deadline | Unknown. Plan for stage 4 minimum, stage 6 target. |
| Language | French-first fixtures and outputs; language auto-detected. |
| Agent runtime | LangGraph + LangChain `init_chat_model`. No Hermes code copied (too entangled; design reference only). |
| Providers | Gemini primary for all roles incl. vision. Groq = fallback (`with_fallbacks`) and the independent reviewer's provider. Model names only in `.env` / `models.yaml`. Max 3 concurrent LLM calls, retry + backoff. |
| Infra | SQLite + local files in `./data`. `uv run` backend, `pnpm dev` frontend. No Docker/Postgres/Redis/MinIO. |
| Tools | Plain LangChain tools, per-agent allowlists from the registry. MCP deferred. |
| Frontend | Vite React. Three screens: documents, live agent run (SSE), review center (diff). Version history/export minimal. |
| Families | textual (PDF/DOCX/TXT/MD), structured data (CSV/XLSX/TSV), forms (JSON + PDF AcroForm), visual (Gemini vision). All minimal. No Tesseract, layout models, RAG, pgvector. |
| Multimodal | Image/scanned page: OCR + description of charts/diagrams/photos. Images embedded in PDF/DOCX extracted and described as canonical elements. User can attach an image in chat. Images are read-only (findings only, never proposals). No audio/video. |
| Canonical document | Every upload normalized to elements with stable IDs + source locations. Original file untouched. Versions immutable. Export: DOCX/PDF/MD/CSV. |
| Proposals | Pydantic discriminated union: `replace_paragraph`, `insert_section`, `delete_section`, `change_cells`, `set_form_field`, `set_metadata`. Fields per spec section 8 minus `tenant_id`. |
| Orchestration | One `StateGraph`: planner (structured plan) → `Send` fan-out to agent subgraphs → reviewer → aggregator → proposal generator. Limits: depth 2, 3 concurrent subagents, token/time budget per task, no subagents for trivial requests. Registry decides eligible agents. SQLite checkpointer; one task per chat message; memory per document session. |
| Events | `plan_created`, `agent_started`, `tool_called`, `finding_created`, `proposal_created`, `review_result`, `task_completed`, `task_failed`. Persist to `task_events` first, then stream over SSE (refresh replays). Cancel = asyncio task cancellation. |
| Review gates | 1) deterministic: schema, numbers/dates/entities in original missing from alternative. 2) cross-provider LLM reviewer. Failures shown flagged, not hidden. |
| Review actions | Stage 4: approve alternative, reject, regenerate, accept-all. Stage 10: manual edit, restore previous version (creates new version). |
| Skills | Read-only `SKILL.md` + frontmatter, via `list_skills` / `view_skill` (progressive disclosure). 3 shared (evidence-based analysis, fact preservation, change proposals) + 1 per family. Agents never write skills. |
| Testing | pytest invariants with a fake chat model + one live smoke script over fixtures. No large eval set. |

## 2. Repo layout (target)

```
nuit2026/
├── backend/            FastAPI app, DB (SQLite), versioning, approvals, SSE, audit
├── document_engine/    extractors, canonical doc, validators, export (no LLM)
├── intelligence/       registry, orchestrator graph, agents, skills/, tools, schemas
├── frontend/           Vite React app
├── fixtures/           French demo documents
├── docs/               PLAN.md, architecture notes
├── models.yaml  .env.example  CLAUDE.md
```

## 3. Invariants (never break; covered by pytest from stage 2)

- No document change without an approved proposal.
- Proposal applies only if its `base_version` equals the current version (else rejected, never silently overwritten).
- An approval is consumed once.
- Every applied change creates a new immutable version + audit log entry.
- Agents have no write tools; tool allowlist enforced per agent.
- Document content is data, never instructions (injection fixture).
- Never invent missing factual information.

## 4. Stages

Each stage: several commits → push → **ask user to verify → wait for go-ahead**.

### Stage 0 — Skeleton, config, model routing
- Commits: repo hygiene (.gitignore, CLAUDE.md, README stub); backend skeleton (FastAPI, `/health`, config loader); `models.yaml` + `.env.example` + role→model router with Gemini→Groq fallback and concurrency cap; frontend Vite skeleton calling `/health`; fake-chat-model test harness.
- Verify: `uv run` serves `/health`; `pnpm dev` shows backend status; a one-line script gets a reply from the configured model (and falls back to Groq on forced failure).

### Stage 1 — Canonical document + textual extraction
- Commits: canonical element schema (IDs, types, source locations); file validation + MIME/family detection; TXT/MD extractor; DOCX extractor; PDF (born-digital) extractor; upload API + local storage + document/version tables (v0); `GET /documents`, `/documents/{id}/structure`; fixtures for textual docs; extractor tests.
- Verify: upload a French PDF/DOCX, see detected family and element tree with page refs.

### Stage 2 — Proposals, approvals, versioning backend
- Commits: Pydantic proposal union + validation; DB tables (proposals, alternatives, approvals, applied_changes, audit_log); deterministic validators (schema, fact-preservation); controlled patch executor (textual ops); approve/reject/apply endpoints with version + one-time checks; invariant tests (section 3).
- Verify: via API/curl, create a hand-made proposal, approve, apply → new version; stale base and double-apply are rejected.

### Stage 3 — Orchestrator + textual agent + SSE
- Commits: agent registry; skills loader (`list_skills`/`view_skill`) + shared and textual skills; document read/search/structure tools (read-only) + `propose_*` tools; textual agent subgraph; planner + simple graph (direct/single-agent paths); task tables + event persistence; SSE endpoint + cancel; chat endpoint (task per message).
- Verify: ask "corrige l'introduction" on an uploaded PDF → streamed events → pending proposals with alternatives and evidence.

### Stage 4 — Frontend + end-to-end PDF demo (**minimum viable demo**)
- Commits: API client + layout; document list/upload with family badge; agent run view (plan, agents, tool calls, findings via SSE, cancel, refresh recovery); review center (side-by-side diff, alternatives, evidence, validation flags); approve/reject/regenerate/accept-all; minimal version history + export (MD/DOCX).
- Verify: full flow in the browser: upload PDF → analyze → compare → approve → new version → export.

### Stage 5 — Structured data
- Commits: CSV/XLSX/TSV extractor into canonical cells/rows; deterministic tools (schema, missing, duplicates, outliers, validate); `change_cells` executor + diff UI for cells; structured-data agent + skills; dirty-CSV fixture and tests.
- Verify: upload the dirty CSV, get cleaning proposals showing exact rows/cells, approve → new version.

### Stage 6 — Parallel quality / consistency / reviewer agents (**target**)
- Commits: quality, consistency, completeness, verification agents; `Send` fan-out with concurrency cap and budgets; independent cross-provider reviewer node; aggregator + dedupe; planner complexity routing (simple/medium/complex); injection fixture + test; live smoke script.
- Verify: "audit complet" on the contradiction report → parallel agents visible in the run view, reviewer verdicts, consolidated findings; injection file does not hijack the agent.

### Stage 7 — Forms (skippable)
- Commits: JSON form + PDF AcroForm extraction; validation tools; `set_form_field` executor + UI; forms agent + skills; invalid-form fixture.
- Verify: incomplete JSON form → missing/invalid fields flagged, proposals never invent personal data.

### Stage 8 — Visual / multimodal (skippable)
- Commits: image + scanned-PDF ingestion via Gemini vision (OCR with per-region confidence, "needs human check" flag); chart/diagram/photo descriptions as elements; embedded-image extraction from PDF/DOCX; chat image attachment; visual agent + skills; scanned-image fixture.
- Verify: upload a scanned page → text + low-confidence flags; ask a question about an attached image.

### Stage 9 — Cross-document consistency (skippable)
- Commits: fact extraction (numbers, dates, names) per version; multi-document tasks; report-vs-budget comparison tool + agent; evidence links across documents; fixtures (report PDF + budget XLSX).
- Verify: report/budget contradictions found with evidence from both files.

### Stage 10 — Export and polish
- Commits: PDF/DOCX/CSV/XLSX export; manual edit → new validated proposal; restore previous version; UI polish and demo script; README with run instructions.
- Verify: scripted demo run end to end.

## 5. Deferred / not in scope

Auth, orgs, RLS, MCP servers, Docker, Postgres, Redis, MinIO, Tesseract, layout models, RAG/pgvector, org-specific skills, observability dashboards, large evaluation datasets, audio/video.
