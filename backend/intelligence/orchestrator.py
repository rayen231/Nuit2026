"""Main orchestrator: plan -> (direct | sequential | parallel fan-out) -> review -> respond.

One LangGraph. Never applies modifications. Agent selection comes from the registry; guardrails
(eligibility, task caps, concurrency cap, no sub-agent for trivial requests) are deterministic and
wrap the LLM planner. Depth is 2 at most: orchestrator -> specialist (specialists never delegate).
"""
import asyncio
import json
import operator
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Annotated, Any, TypedDict

from langchain_core.messages import HumanMessage, SystemMessage
from langchain_core.tools import BaseTool
from langgraph.graph import END, START, StateGraph
from langgraph.types import Send

from app.llm.chain import ModelChain, text_of
from app.llm.router import load_roles
from document_engine.facts import extract_document_facts
from intelligence.registry import (
    AGENT_REGISTRY,
    DIRECT_SPEC,
    REVIEWER_SPEC,
    AgentSpec,
    eligible_agents,
)
from intelligence.runtime.agent import (
    AgentRunner,
    extract_json,
    make_summarizer,
    run_structured,
    schema_prompt,
)
from intelligence.schemas import Plan, PlanTask, ReviewReport
from intelligence.skills import SkillCatalog, skill_tools
from intelligence.tools.crossdoc import build_crossdoc_tools
from intelligence.tools.datasets import build_dataset_tools
from intelligence.tools.documents import ToolContext, build_document_tools
from intelligence.tools.forms import build_form_tools
from intelligence.tools.visual import build_visual_tools

MAX_PLAN_TASKS = 4
MAX_CONCURRENT_AGENTS = 3
REVIEW_LIMIT = 20
PLANNER_PROMPT = """You are the main orchestrator of DocAgent, a document-intelligence system.
Decide HOW to execute the user's request. Choose the cheapest strategy that works:
- "direct": a simple lookup (page count, language, title, one fact, a short summary of a section).
  You answer with read-only tools. NO sub-agent.
- "single_agent": one specialist can do the job (correct/improve/review one aspect of a document).
- "parallel": a COMPLEX audit of one document: independent specialists each cover a different aspect
  at the same time (e.g. quality + consistency + completeness). Never give two agents the same aspect.
- With SEVERAL documents (e.g. a report + its budget spreadsheet): comparing/checking consistency between them
  is the job of the cross_document agent ("single_agent"); add per-document specialists only if the user also
  asks to analyse each document.
- "sequential": later steps depend on earlier results. "hybrid": a mix of both.
Do NOT delegate single tool calls or mechanical work. Do NOT delegate the whole goal to one worker when
you can answer directly. Choose agents ONLY from the catalog. Each task needs a precise goal (the agent
knows nothing of this conversation) and the document ids it concerns.
Finish with the output contract (one JSON object in a fenced json block)."""
SYNTH_PROMPT = ("You are the DocAgent orchestrator writing the final answer to the user, in French. "
                "Merge the specialists' reports into ONE concise answer: key problems first, what was "
                "proposed, what needs human attention. Never add facts that are not in the reports. "
                "Mention that proposals await the user's review. Max 150 words.")

TRIVIAL = ("combien de pages", "how many pages", "quelle langue", "what language", "titre du",
           "nombre de pages", "nombre de sections")
AUDIT_WORDS = ("audit complet", "audit approfondi", "évaluation complète", "evaluation complete",
               "full audit", "analyse complète", "analyse complete", "qualité globale")


class OrchestrationError(Exception):
    pass


@dataclass
class DocBundle:
    doc_id: str
    version: int
    canon: Any
    meta: dict


@dataclass
class Deps:
    """Everything the orchestrator needs from the application layer (injectable for tests)."""
    load_doc: Callable[[str], DocBundle]
    create_proposal: Callable[[dict], dict]
    create_finding: Callable[[str, dict, str | None, str], dict]  # (doc_id, payload, task, agent)
    chain_factory: Callable[..., ModelChain]
    emit: Callable[[str, dict], None]
    is_cancelled: Callable[[], bool] = lambda: False
    start_child: Callable[[str, str, str], str] = lambda agent, goal, doc: ""  # -> child task id
    finish_child: Callable[..., None] = lambda *a, **k: None
    collect_artifacts: Callable[[str], dict] = lambda root: {"findings": [], "proposals": []}
    save_review: Callable[[str, str, dict], None] = lambda kind, id_, review: None
    facts_for: Callable[[Any], list] = lambda bundle: extract_document_facts(bundle.canon)
    get_asset: Callable[[str, str], tuple[bytes, str] | None] = lambda doc_id, element_id: None
    vision_ask: Callable[[bytes, str, str], Any] = None  # type: ignore[assignment]  # async (bytes, mime, question)
    attachments: list[dict] = field(default_factory=list)  # [{id, filename, mime, bytes}]
    skills: SkillCatalog = field(default_factory=SkillCatalog)
    root_task_id: str | None = None


class _State(TypedDict, total=False):
    message: str
    history: list[dict]
    docs: list[DocBundle]
    plan: Plan
    answer: str
    results: Annotated[list[dict], operator.add]  # parallel workers append here
    review: dict


def _doc_line(b: DocBundle) -> str:
    c = b.canon
    return (f"- id={b.doc_id} name={b.meta.get('name')} families={c.info.families} "
            f"language={c.info.language} pages={c.info.page_count} version={b.version} "
            f"sections={len(c.outline())}")


def _families(docs: list[DocBundle]) -> list[str]:
    return sorted({f for d in docs for f in d.canon.info.families})


def _fallback_plan(message: str, docs: list[DocBundle]) -> Plan:
    agents = eligible_agents(_families(docs), len(docs))
    low = message.lower()
    if len(docs) > 1 and any(a.name == "cross_document" for a in agents):
        return Plan(strategy="single_agent", complexity="complex", rationale="fallback: several documents",
                    tasks=[PlanTask(agent="cross_document", goal=message, document_ids=[d.doc_id for d in docs])])
    if any(t in low for t in TRIVIAL) or not agents:
        return Plan(strategy="direct", complexity="simple", rationale="fallback: trivial/no agent")
    doc_id = docs[0].doc_id
    names = {a.name for a in agents}
    if any(w in low for w in AUDIT_WORDS) and {"quality", "consistency", "completeness"} <= names:
        return Plan(strategy="parallel", complexity="complex", rationale="fallback: full audit",
                    tasks=[PlanTask(agent=n, goal=message, document_ids=[doc_id])
                           for n in ("quality", "consistency", "completeness")])
    first = next((a for a in agents if a.name in ("textual_document", "structured_data")), agents[0])
    return Plan(strategy="single_agent", complexity="medium", rationale="fallback plan",
                tasks=[PlanTask(agent=first.name, goal=message, document_ids=[doc_id])])


def _guard(plan: Plan, message: str, docs: list[DocBundle]) -> Plan:
    """Deterministic guardrails over the LLM plan."""
    ids = {d.doc_id for d in docs}
    allowed = {a.name for a in eligible_agents(_families(docs), len(docs))}
    if any(t in message.lower() for t in TRIVIAL):
        return Plan(strategy="direct", complexity="simple", rationale="trivial request: no sub-agent")
    seen: set = set()
    tasks: list[PlanTask] = []
    for t in plan.tasks:
        key = (t.agent, tuple(sorted(t.document_ids)))
        if t.agent in AGENT_REGISTRY and t.agent in allowed and key not in seen and len(tasks) < MAX_PLAN_TASKS:
            seen.add(key)
            tasks.append(PlanTask(agent=t.agent, goal=t.goal or message,
                                  document_ids=[i for i in t.document_ids if i in ids] or [docs[0].doc_id]))
    if plan.strategy == "direct":
        return Plan(strategy="direct", complexity="simple", rationale=plan.rationale)
    if not tasks:
        return _fallback_plan(message, docs)
    strategy = plan.strategy
    if len(tasks) == 1 and strategy in ("parallel", "sequential", "hybrid"):
        strategy = "single_agent"  # nothing to parallelise
    if strategy == "single_agent":
        tasks = tasks[:1]
    return Plan(strategy=strategy, complexity=plan.complexity, rationale=plan.rationale, tasks=tasks)


class Orchestrator:
    def __init__(self, deps: Deps):
        self.deps = deps
        self.bundles: dict[str, DocBundle] = {}
        self.graph = self._build()

    # ------------------------------------------------------------------ helpers
    def _tools_for(self, spec: AgentSpec, bundle: DocBundle, agent_task_id: str | None
                   ) -> tuple[list[BaseTool], ToolContext]:
        d = self.deps
        ctx = ToolContext(
            doc_id=bundle.doc_id, version=bundle.version, canon=bundle.canon, doc_meta=bundle.meta,
            task_id=agent_task_id or d.root_task_id, agent=spec.name, emit=d.emit,
            get_asset=lambda eid: d.get_asset(bundle.doc_id, eid), vision_ask=d.vision_ask,
            create_proposal=d.create_proposal,
            create_finding=lambda p: d.create_finding(bundle.doc_id, p, agent_task_id or d.root_task_id, spec.name))
        if len(self.bundles) > 1:  # multi-document task: cross-document tools exist only then
            ctx.bundles = self.bundles
            ctx.facts_for = lambda did: d.facts_for(self.bundles[did])
        all_tools = {**build_document_tools(ctx), **build_dataset_tools(ctx), **build_form_tools(ctx),
                     **build_visual_tools(ctx),
                     **(build_crossdoc_tools(ctx) if len(self.bundles) > 1 else {})}
        names = [n for n in spec.tools if n in all_tools]
        tools = [all_tools[n] for n in names]
        if spec.skill_categories:
            tools += skill_tools(d.skills, set(names), spec.skill_categories)
        return tools, ctx

    def _runner(self, spec: AgentSpec, bundle: DocBundle, agent_task_id: str | None) -> AgentRunner:
        tools, _ = self._tools_for(spec, bundle, agent_task_id)
        chain = self.deps.chain_factory(spec.model_role, tools, self.deps.emit)
        names = {t.name for t in tools}
        index = self.deps.skills.index_prompt(
            self.deps.skills.visible(names, spec.skill_categories or set()), "restrained"
        ) if spec.skill_categories else ""
        return AgentRunner(
            spec.name, spec.system_prompt + ("\n\n" + index if index else ""), chain, tools,
            spec.limits, emit=self.deps.emit, summarizer=make_summarizer(chain),
            is_cancelled=self.deps.is_cancelled)

    # ------------------------------------------------------------------ nodes
    async def _plan(self, s: _State) -> dict:
        d = self.deps
        d.emit("status", {"kind": "planning"})
        docs = s["docs"]
        if d.attachments:  # an attached image is answered by vision + read-only tools: no sub-agent
            plan = Plan(strategy="direct", complexity="simple", rationale="Image jointe : analyse par le modèle de vision")
            d.emit("plan_created", {"plan": plan.model_dump()})
            return {"plan": plan}
        catalog = [a.catalog_entry() for a in eligible_agents(_families(docs), len(docs))]
        hist = "\n".join(f"{m['role']}: {m['content'][:300]}" for m in s.get("history", [])[-6:])
        msg = ("Documents:\n" + "\n".join(_doc_line(b) for b in docs)
               + f"\n\nAgent catalog:\n{json.dumps(catalog, ensure_ascii=False)}"
               + (f"\n\nRecent conversation:\n{hist}" if hist else "")
               + f"\n\nUser request: {s['message']}\n\n{schema_prompt(Plan)}")
        plan: Plan | None = None
        chain = d.chain_factory("orchestrator", None, d.emit)
        for _ in range(2):  # initial attempt + one bounded retry
            try:
                ai = await chain.ainvoke([SystemMessage(PLANNER_PROMPT), HumanMessage(msg)], use_tools=False)
                plan = Plan.model_validate(extract_json(text_of(ai.content)))
                break
            except Exception as exc:  # noqa: BLE001 - invalid plan -> retry once, then deterministic
                msg += f"\n\nYour previous reply was invalid ({str(exc)[:200]}). Reply again with one valid JSON object in a fenced json block."
        plan = _guard(plan or _fallback_plan(s["message"], docs), s["message"], docs)
        d.emit("plan_created", {"plan": plan.model_dump()})
        return {"plan": plan}

    def _route(self, s: _State) -> Any:
        plan = s["plan"]
        if plan.strategy == "direct":
            return "direct"
        if plan.strategy in ("parallel", "hybrid"):
            sem_docs = {b.doc_id: b for b in s["docs"]}
            sem = asyncio.Semaphore(MAX_CONCURRENT_AGENTS)  # concurrency cap for sub-agents
            return [Send("worker", {"task": t, "bundle": sem_docs[t.document_ids[0]], "sem": sem})
                    for t in plan.tasks]
        return "sequential"

    async def _direct(self, s: _State) -> dict:
        d = self.deps
        bundle = s["docs"][0]
        d.emit("agent_started", {"agent": "direct", "goal": s["message"]})
        context = ""
        for att in d.attachments:  # multimodal: vision answers the question about each attached image
            d.emit("tool_called", {"agent": "vision", "tool": "ask_about_image", "call_id": att["id"],
                                   "args": {"attachment": att["filename"], "question": s["message"][:120]}})
            try:
                seen = await d.vision_ask(att["bytes"], att["mime"], s["message"])
            except Exception as exc:  # noqa: BLE001 - report, do not crash the task
                seen = f"(analyse de l'image indisponible : {str(exc)[:120]})"
            d.emit("tool_result", {"agent": "vision", "tool": "ask_about_image", "call_id": att["id"],
                                   "error": False, "preview": seen[:300]})
            context += f"\nImage jointe « {att['filename']} » - analyse par le modèle de vision : {seen}\n"
        res = await self._runner(DIRECT_SPEC, bundle, None).run(
            f"Document {bundle.doc_id} (v{bundle.version}).{context}\nQuestion: {s['message']}"
            + ("\nReponds en t'appuyant sur l'analyse de l'image ci-dessus (non vérifiée) et, si utile, sur le document."
               if context else ""))
        d.emit("agent_completed", {"agent": "direct", "exit_reason": res.exit_reason})
        return {"answer": res.text or "(pas de réponse)", "results": []}

    async def _run_task(self, task: PlanTask, bundle: DocBundle) -> dict:
        d = self.deps
        spec = AGENT_REGISTRY[task.agent]
        child = d.start_child(spec.name, task.goal, bundle.doc_id)
        d.emit("agent_started", {"agent": spec.name, "goal": task.goal, "task_id": child,
                                 "document_id": bundle.doc_id})
        runner = self._runner(spec, bundle, child or None)
        others = "" if len(self.bundles) < 2 else " Documents of this task: " + "; ".join(
            f"{b.doc_id} = {b.meta.get('name')} (v{b.version})" for b in self.bundles.values()) + "."
        goal = (f"CONTEXT: document id={bundle.doc_id}, name={bundle.meta.get('name')}, "
                f"version={bundle.version}.{others} You know nothing of the prior conversation. "
                f"Your assigned aspect: {', '.join(spec.dimensions) or 'as described in your role'}.\n"
                f"TASK: {task.goal}")
        try:
            if spec.output_schema:
                sr = await run_structured(runner, goal, spec.output_schema)
                summary = sr.value.summary if sr.value else sr.raw
                run, valid = sr.run, sr.schema_valid
            else:
                run = await runner.run(goal)
                summary, valid = run.text, True
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - one failing agent must not sink the others
            d.finish_child(child, type("R", (), {"exit_reason": "error", "error": str(exc)[:300], "tokens": 0})(), "")
            d.emit("agent_completed", {"agent": spec.name, "task_id": child, "exit_reason": "error",
                                       "summary": str(exc)[:200]})
            return {"agent": spec.name, "summary": "", "exit_reason": "error", "error": str(exc)[:300]}
        d.finish_child(child, run, summary)
        d.emit("agent_completed", {"agent": spec.name, "task_id": child, "exit_reason": run.exit_reason,
                                   "schema_valid": valid, "summary": summary[:500]})
        return {"agent": spec.name, "summary": summary, "exit_reason": run.exit_reason, "error": run.error}

    async def _sequential(self, s: _State) -> dict:
        by_id = {b.doc_id: b for b in s["docs"]}
        results = []
        for task in s["plan"].tasks:
            if self.deps.is_cancelled():
                break
            results.append(await self._run_task(task, by_id[task.document_ids[0]]))
        return {"results": results}

    async def _worker(self, payload: dict) -> dict:
        async with payload["sem"]:
            if self.deps.is_cancelled():
                return {"results": []}
            return {"results": [await self._run_task(payload["task"], payload["bundle"])]}

    async def _review(self, s: _State) -> dict:
        """Independent review of findings + proposals by a model from the OTHER provider."""
        d = self.deps
        plan = s["plan"]
        if plan.complexity == "simple" or not d.root_task_id or d.is_cancelled():
            return {}
        arts = d.collect_artifacts(d.root_task_id)
        items = [{"kind": "finding", **f} for f in arts["findings"][:REVIEW_LIMIT]] + \
                [{"kind": "proposal", **p} for p in arts["proposals"][:REVIEW_LIMIT]]
        if not items:
            return {}
        bundle = s["docs"][0]
        d.emit("agent_started", {"agent": "reviewer", "goal": "Revue indépendante des constats et propositions"})
        try:
            runner = self._runner(REVIEWER_SPEC, bundle, None)
            payload = json.dumps([{k: v for k, v in i.items() if k != "kind"} | {"kind": i["kind"]} for i in items],
                                 ensure_ascii=False)
            task = (f"CONTEXT: document id={bundle.doc_id}, version={bundle.version}.\n"
                    f"TASK: review these {len(items)} items (one verdict per id):\n{payload}\n\n{schema_prompt(ReviewReport)}")
            sr = await run_structured(runner, task, ReviewReport)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - review is best-effort
            d.emit("review_result", {"status": "skipped", "error": str(exc)[:200]})
            d.emit("agent_completed", {"agent": "reviewer", "exit_reason": "error"})
            return {}
        counts = {"supported": 0, "needs_attention": 0, "unsupported": 0}
        # independence is a fact, not a promise: record whether the reviewer ran on another provider
        author_providers = {load_roles()[AGENT_REGISTRY[t.agent].model_role].primary.provider
                            for t in plan.tasks if t.agent in AGENT_REGISTRY
                            and AGENT_REGISTRY[t.agent].model_role in load_roles()}
        reviewer_provider = runner.chain.last_slot.split(":", 1)[0]
        independent = bool(reviewer_provider) and reviewer_provider not in author_providers
        if sr.value:
            kinds = {i["id"]: i["kind"] for i in items}
            for v in sr.value.verdicts:
                if v.id in kinds:
                    d.save_review(kinds[v.id], v.id, {"verdict": v.verdict, "reason": v.reason,
                                                       "reviewer": runner.chain.last_slot,
                                                       "independent": independent})
                    counts[v.verdict] += 1
        d.emit("review_result", {"status": "done" if sr.value else "invalid_output", "reviewer": runner.chain.last_slot,
                                 "reviewed": sum(counts.values()), "independent": independent, **counts})
        d.emit("agent_completed", {"agent": "reviewer", "exit_reason": sr.run.exit_reason})
        return {"review": {**counts, "reviewer": runner.chain.last_slot, "independent": independent}}

    async def _respond(self, s: _State) -> dict:
        if s.get("answer"):
            return {}
        d = self.deps
        results = s.get("results", [])
        parts = []
        for r in results:
            line = f"[{r['agent']}] " + (r["summary"].strip() or "(aucun résumé)")
            if r["exit_reason"] != "completed":
                line += f"\n(Attention : l'agent s'est arrêté ({r['exit_reason']}" + (f": {r['error']}" if r["error"] else "") + "))"
            parts.append(line)
        rv = s.get("review")
        facts = ""
        if d.root_task_id:
            a = d.collect_artifacts(d.root_task_id)
            facts = f"{len(a['findings'])} constat(s), {len(a['proposals'])} proposition(s) en attente de relecture."
        if rv:
            facts += (f" Revue {'indépendante' if rv.get('independent') else '(MÊME fournisseur, non indépendante)'} ({rv['reviewer']}) : {rv['supported']} étayé(s), "
                      f"{rv['needs_attention']} à vérifier, {rv['unsupported']} non étayé(s).")
        answer = ""
        if len(results) > 1:  # unified response across specialists
            try:
                chain = d.chain_factory("orchestrator", None, d.emit)
                ai = await chain.ainvoke([SystemMessage(SYNTH_PROMPT),
                                          HumanMessage("\n\n".join(parts) + f"\n\nFaits : {facts}")], use_tools=False)
                answer = text_of(ai.content).strip()
            except Exception:  # noqa: BLE001 - fall back to concatenation
                answer = ""
        if not answer:
            answer = "\n\n".join(parts) or "Aucun résultat."
            if facts:
                answer += f"\n\n{facts}"
        return {"answer": answer}

    # ------------------------------------------------------------------ graph
    def _build(self):
        g = StateGraph(_State)
        for name, fn in [("plan", self._plan), ("direct", self._direct), ("sequential", self._sequential),
                         ("worker", self._worker), ("review", self._review), ("respond", self._respond)]:
            g.add_node(name, fn)
        g.add_edge(START, "plan")
        g.add_conditional_edges("plan", self._route, ["direct", "sequential", "worker"])
        g.add_edge("direct", "respond")
        g.add_edge("sequential", "review")
        g.add_edge("worker", "review")
        g.add_edge("review", "respond")
        g.add_edge("respond", END)
        return g.compile()

    async def run(self, message: str, doc_ids: list[str], history: list[dict] | None = None) -> dict:
        docs = [self.deps.load_doc(i) for i in doc_ids]
        self.bundles = {b.doc_id: b for b in docs}
        out = await self.graph.ainvoke({"message": message, "history": history or [], "docs": docs,
                                        "results": []})
        return {"answer": out["answer"], "plan": out["plan"].model_dump(),
                "results": out.get("results", []), "review": out.get("review")}
