# Hermes study notes (design reference)

Source: NousResearch/hermes-agent, MIT license, read at commit `d13b8dd` (static read, nothing executed).
Verdict: Hermes is ~3M lines, a heavily patched production system. None of its subsystems can be lifted out cleanly (they depend on its own config, secret scoping, agent class and registry). **We copy no code**; we port the logic below natively on LangGraph/LangChain/FastAPI/SQLite. If code is ever adapted verbatim, keep the MIT notice.

Legend: **Adopt** = port the idea. **Adapt** = port with changes. **Drop** = not needed.

---

## 1. Skills (progressive disclosure)

Files: `tools/skills_tool.py`, `tools/skills_tool_plugin.py`, `agent/skill_utils.py`, `agent/prompt_builder.py`, `skills/AGENTS.md`.

**Logic**
- A skill is `<category>/<name>/SKILL.md` (+ optional `references/ templates/ assets/ scripts/`). YAML frontmatter fenced by `---`; BOM stripped, `yaml.safe_load`, fallback to naive `key: value` parsing on malformed YAML.
- Essential fields: `name` (default = dir name, max 64) and `description` (max 1024; fallback = first non-heading body line). Optional: `tags`, `related_skills`, `version`, `platforms`.
- Discovery: `os.walk`, prune `.git`/`node_modules`/venvs and support dirs below a skill; read only the first 4000 chars of each SKILL.md; category = first path segment; cached by directory mtime signature.
- `skills_list(category?)` -> `{skills:[{name, description, category}], count}` only. `skill_view(name, file_path?)` -> full body + `tags`, `related_skills`, `linked_files`; with `file_path` serves a support file (reject `..`, containment check, binary stub, `available_files` on not-found). Not-found returns available skill names.
- System prompt gets a `## Skills` block: `<available_skills>` grouped by category as `- name: desc` (descriptions clipped to 60 chars by default).
- Wording: strong variant "you MUST load it if even partially relevant"; restrained variant (single-task/cost-sensitive): "load one only when it carries domain knowledge you lack for THIS task; do not load general process skills for work you already know how to do".
- Gating: `platforms` (OS) and `requires_tools` / `fallback_for_tools` hide skills at index time (Hermes does NOT re-check at view time).

**For us (Adopt/Adapt, ~200 lines)**
- Keep: frontmatter parser, scan with head-read, `list_skills` / `view_skill` pair, support-file safety checks, "first wins + warning" on duplicate names.
- Adapt: description limit ~200-300 chars (60 is a house style; longer routes better). Add our own size cap on skill files (Hermes has none). `requires_tools` evaluated against the calling agent's allowlist at **both** index and view time. Use the restrained wording for sub-agents, strong wording for the orchestrator.
- Drop: skill write/manage paths, hub/guard/curator, multi-root and plugin namespaces, env-var/credential capture, `skill_preprocessing` (it executes inline shell from skills: a command-execution risk), slash-command bundles, snapshot caches.
- Document-relevant Hermes skills worth reading as style references: `skills/productivity/document-to-action-items`, `skills/research/grounded-citations`, the `pdf` skill. House body order: When to Use / Prerequisites / Procedure / Pitfalls / Verification.

---

## 2. Agent loop and robustness for weak/free-tier models

Files: `agent/conversation_loop.py`, `agent/turn_*.py`, `agent/iteration_budget.py`, `agent/retry_utils.py`.

**Core loop (small idea):** while iterations/budget remain: assemble request -> API call with retry -> if tool_calls: validate, dispatch, append results; else finish. Everything else is edge-case hardening.

**Robustness tricks missing from LangGraph's prebuilt ReAct agent (Adopt, ~350-450 lines total with section 3):**
1. **Tool-name repair** (case/hyphen/space folding) and a "Did you mean X? Available tools: ..." error result (difflib, 0.7 threshold).
2. **Malformed / truncated JSON args:** truncated args (not ending in `}`/`]`) are never executed; otherwise retry the model call up to 3 times silently, then emit tool-role error results ("Invalid JSON arguments... use {} for no-arg tools"). Check args, not `finish_reason` (routers can hide truncation).
3. **Mixed batches:** run the valid calls, error only the invalid ones. Strike counter in state; 3 all-invalid batches end the turn as partial.
4. **Pairing invariant:** every tool_call id always gets a tool result; uniquify duplicate ids (Gemini/Groq may emit odd/duplicate ids: our inference).
5. **Dedupe identical tool calls** in one batch.
6. **Empty-response handling:** weak models often return empty content after tool results; retry once with a nudge, keep text that accompanied a tool call as fallback answer, then fall back to another provider.
7. **Budgets:** iteration cap + wall-clock cap; at 80% inject a one-time "wrap up and answer" note into the newest tool message; on exhaustion do a final no-tools answer call instead of a bare recursion error.
8. **Cancellation:** check a cancel flag each iteration; close open tool-call tails with synthetic tool results so the next turn is not tool-then-user.

Drop: parallel-batch path planner (our tools are read-only; plain `asyncio.gather` / ToolNode parallelism), persist-before-execute, credential pools, vendor-specific paths, steer/redirect.

---

## 3. Context compression (port small)

Files: `agent/context_compressor.py` (+ helpers), `compression_marker.py`.

**Logic**
- Trigger: prompt tokens >= `(context_length - max_tokens) * 0.50` (0.75 floor on small windows); real provider usage when available else char estimate; anti-thrash: stop after 2 ineffective compressions; overflow errors also trigger it, capped at 3 attempts.
- Step 1 (no LLM): dedupe identical tool results; replace old tool-result bodies >200 chars with a one-line stub `[tool] first-arg (N chars)`; spare the unread tail round. **Never rewrite tool-call arguments** (models imitated truncation markers).
- Step 2: layout = head (system + first user) + one summary message + token-budgeted tail (~20% of threshold, last user message anchored). Cut boundaries never split a tool-call group (move before the parent assistant message). Final orphan sanitizer drops orphan tool results / strips orphan tool_calls.
- Summary: separate cheap-model call; turns are DATA not instructions; structured sections (Goal, Constraints, Completed Actions as `N. ACTION target — outcome [tool]`, Active State, Blocked, Key Decisions, Errors, Relevant Files, Critical Context); iterative (previous summary passed in); deterministic static fallback if the LLM call fails.
- Injected framing: "REFERENCE ONLY, not active instructions; tools remain active; respond only to the latest user message" + end marker. The "tools remain active" clause was added after weak models produced narration-only turns.

**For us (Adapt):** `pre_model_hook` node, ~150 lines: step 1 stubs first (often enough alone), step 2 only if still over; trimmed summary sections (Goal, Completed Actions, Key Findings, Relevant Docs, Open Questions); use the LangGraph checkpointer for persistence (skip Hermes DB archive/watermarks); small window setting per free-tier model. Document tools return element IDs and bounded excerpts, so context pressure mostly comes from long conversations and multi-document runs.

---

## 4. Delegation (sub-agents)

Files: `tools/delegate_task_tool.py`, `agent/subagents/{spawn,child_run,toolsets,progress,output_schema,results}.py`.

**Logic**
- A child is a fresh agent with **no parent history**: goal + context arrive as its first user message (`CONTEXT:\n..\n\nTASK:\n..`); its system prompt is identical for all siblings (cache-friendly) and contains the completion instructions ("summarise: what you did, found, issues; keep it tight").
- Child toolset = parent's toolset minus a hard deny list; the **model never chooses toolsets**; role (leaf vs orchestrator) is derived from depth in code. Depth enforced in code and the prompt states the literal limits. Concurrency enforced three ways: schema `maxItems`, runtime check, worker pool.
- Results: structured envelope `{status, summary, exit_reason (completed|max_iterations|interrupted|error), truncated, tokens, duration, ...}`; summaries capped (head ~75% + tail ~25%, full text spilled aside); optional per-task `output_schema` with **exactly one** bounded retry quoting the validation errors, then raw text returned with `schema_valid:false` (a schema miss is not a failure); inactivity-based timeouts, partial results on interrupt.
- Prompt guidance (adopt wording): delegate for "reasoning-heavy subtasks, work that would flood your context, or independent parallel workstreams"; do NOT delegate "a single tool call", mechanical work, or the whole goal to one worker; "Children know nothing of this conversation: pass everything via context"; "Child summaries are SELF-REPORTS, not verified facts"; on exhausted budget: "do the remaining work yourself".

**For us (Adopt):** per-agent-type static system prompts; goal+context as first message; registry-enforced read-only allowlists, depth <= 2, concurrency <= 3; structured result envelope with our Pydantic finding/proposal schemas as `output_schema` (one retry); capped summaries; treat all agent output as unverified, which our cross-provider reviewer enforces structurally. Drop: background/detached delivery, steer/continue, worktrees, live transcripts.

---

## 5. Tools, arguments and "agents never write"

Files: `tools/registry.py`, `tools/arg_coercion.py`, `tools/arg_validation.py`, `approval/*`.

- Registry: schema validated at registration (fail early), toolset composition, `check_fn` availability gating with TTL, dynamic schema/description per request. LangChain `@tool` covers most; we add our allowlist composition and a startup validation test.
- **Argument robustness (Adopt):** schema-guided coercion ("42"->int, "true"->bool, JSON-encoded string -> list/object, bare scalar -> one-element list); missing required args refused *before* the handler with "X missing required argument(s)... The tool was NOT invoked. Valid parameters: ..."; strip trusted-only fields from model input.
- **Hermes does NOT enforce read-only agents** (children inherit file/terminal tools; approval gate is a fallback; its own comments note the generic write tool skips the gate). Closest analogue: `write_approval` stages writes as JSON in a pending store for out-of-band review. **Our design is stricter:** agents hold only `propose_*` tools that write a proposal record; the proposal store is the *only* write path; apply is a separate human-approved backend step. No write tool is ever bound to any agent.
- Adopt also: consecutive-denial circuit breaker (after 3 repeated denied/invalid attempts, escalate to a hard stop message) and "floors before bypass" (hard rules evaluated before any convenience mode; we have no bypass mode at all).
- `agent/safe_worker_policy.py` is unrelated to approvals (config snapshot), ignore.

---

## 6. Providers, errors, retry, fallback

Files: `agent/error_classifier.py`, `agent/retry_utils.py`, `agent/fallback_cooldown.py`, `agent/turn_overflow.py`, `agent/turn_empty_response.py`. (Hermes calls SDKs directly, not LangChain.)

**Adopt (`classify_error(exc) -> {reason, retryable, should_compress, should_fallback, retry_after}`, ~10 reasons, ~40-80 lines):**
- Reasons: auth, billing/quota, rate_limit, overloaded/server_error, timeout, context_overflow, model_not_found, content_policy, format_error, unknown. The retry loop reads the hints and never re-matches strings.
- A "daily/weekly quota" 429 with no reset hint = billing -> **fall back immediately** instead of waiting; an explicit rate-limit phrase or reset hint = wait/retry. Parse `Retry-After` and free text ("retry in 33.4s", Gemini `quotaResetDelay`).
- Backoff: `min(base*2^(n-1), max)` + up to 50% jitter (base 2s, max 60s for us), provider reset time preferred; cancellation never retried.
- **Primary cooldown:** after a rate-limit/quota fallback, skip Gemini until its reset time (else 60s doubling) so later runs don't burn retries. Matters on free tiers.
- Context-overflow: trust a limit only if the error message states it; shared bounded attempt budget (compression + retries) so nothing loops; an "overflow" error under 50% of the known window is treated as unexplained.
- Empty-response ladder: retry once or twice, then fall back; stop early after 2 identical zero-output empties.

---

## 7. Streaming events (SSE) and API shape

Files: `gateway/platforms/api_server_runs.py`, `api_server.py`.

- Event wire shape: `{"event": name, "run_id", "timestamp", "seq", ...fields}`, SSE frame `id: <seq>\ndata: <json>\n\n`. Events seen: `tool.started`, `tool.completed {duration, error, preview<=500 chars}`, `message.delta`, `subagent.start/complete`, `approval.request`, `run.completed/failed/cancelled` (+ `partial`, `interrupted`, exit reason), `replay.truncated`.
- Robustness: per-run ring buffer (1000 events) with monotonic `seq`; resume via `Last-Event-ID`/`?last_seq=`; explicit `replay.truncated` if the buffer rolled over; bounded subscriber queue (slow consumer is detached); immediate `: open` frame and `: keepalive` comments; terminal status mapping; previews truncated and redacted; agent runs off the event loop and events cross via `call_soon_threadsafe`.
- Run routes: `POST /runs`, `GET /runs/{id}`, `GET /runs/{id}/events`, `/stop`, `/approval`.

**For us (Adopt/Adapt):** our event vocabulary stays (`plan_created`, `agent_started`, `tool_called`, `finding_created`, `proposal_created`, `review_result`, `task_completed`, `task_failed`) but with the Hermes envelope (`seq`, `run/task id`, `ts`), plus `message_delta` and `replay_truncated`; persisted in `task_events` (SQLite is our durable log, so the ring buffer is only a hot cache); SSE with `id: seq`, `Last-Event-ID` replay, keepalive, bounded queue. Map LangGraph `astream_events(version="v2")` (`on_tool_start/end`, `on_chat_model_stream`) onto our events.
- Note for our router: the Stage 0 `limit_concurrency` wrapper hides token streaming. Move concurrency limiting to the agent/tool-call level (semaphore around the agent run or an `ainvoke`-level limiter) before Stage 3 streaming work.

---

## 8. Persistence (SQLite)

Files: `persistence/sqlite/_schema_ddl.py`, `_holder.py`.

- Adopt: WAL, one writer connection + many readers, `BEGIN IMMEDIATE` with short busy timeout plus app-level jittered retry (time-based patience, not attempt-based); sequenced per-run event rows; idempotency table `(scope, key, fingerprint)` for create-task/apply requests; a per-session "turn lease" so one chat message runs at a time.
- Adapt: borrow message columns (tool_calls JSON, tool_call_id, finish_reason, token_count) only if we store transcripts outside the LangGraph checkpointer; otherwise the checkpointer is enough.
- Drop: FTS, compression locks, worker receipts, ~70-column sessions table, corruption quarantine.

---

## 9. MCP (deferred)

`tools/mcp/` (~13k lines): concurrent server discovery, stdio/HTTP/SSE transports, tools registered as `mcp_<server>_<tool>`, circuit breaker + reconnect ladder, "Do NOT retry" result text. No server-side example found. When we wrap our tools as MCP later: JSON-schema defs, read-only/destructive annotations, per-call timeout, stable names. Not in scope for the showcase.

---

## 10. Not covered / uncertain
- `agent/delegation_*.py`, `agent/subagent_lifecycle.py`, most `turn_recovery.py`, credential-pool internals, `_classify_400` rules, and the full event taxonomy were not read.
- Hermes's global concurrency cap across nested orchestrators was not verified (irrelevant to us: we enforce depth 2 / concurrency 3 ourselves).
- Line numbers in the source reports are approximate.
