"""Main orchestrator: plan -> (direct | delegate to specialists) -> respond. One LangGraph.

Never applies modifications. Agent selection comes from the registry; guardrails (eligibility,
task caps, no sub-agent for trivial requests) are deterministic and wrap the LLM planner.
"""
import json
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, TypedDict

from langchain_core.messages import HumanMessage, SystemMessage
from langchain_core.tools import BaseTool
from langgraph.graph import END, START, StateGraph

from app.llm.chain import ModelChain, text_of
from intelligence.registry import AGENT_REGISTRY, DIRECT_SPEC, AgentSpec, eligible_agents
from intelligence.runtime.agent import (
    AgentRunner,
    extract_json,
    make_summarizer,
    run_structured,
    schema_prompt,
)
from intelligence.schemas import Plan, PlanTask
from intelligence.skills import SkillCatalog, skill_tools
from intelligence.tools.datasets import build_dataset_tools
from intelligence.tools.documents import ToolContext, build_document_tools

MAX_PLAN_TASKS = 3
PLANNER_PROMPT = """You are the main orchestrator of DocAgent, a document-intelligence system.
Decide HOW to execute the user's request. Choose the cheapest strategy that works:
- "direct": a simple lookup (page count, language, title, one fact, a short summary of a section).
  You answer with read-only tools. NO sub-agent.
- "single_agent": one specialist can do the job (analyse/correct/improve/review a document).
- "sequential"/"parallel"/"hybrid": only for complex multi-document or multi-aspect audits.
Do NOT delegate single tool calls or mechanical work. Do NOT delegate the whole goal to a worker
when you can answer directly. Choose agents ONLY from the catalog. Each task needs a precise goal
(the agent knows nothing of this conversation) and the document ids it concerns.
Reply with ONLY the JSON object of the output contract."""

TRIVIAL = ("combien de pages", "how many pages", "quelle langue", "what language", "titre du",
           "nombre de pages", "nombre de sections")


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
    skills: SkillCatalog = field(default_factory=SkillCatalog)
    root_task_id: str | None = None


class _State(TypedDict, total=False):
    message: str
    history: list[dict]
    docs: list[DocBundle]
    plan: Plan
    answer: str
    results: list[dict]


def _doc_line(b: DocBundle) -> str:
    c = b.canon
    return (f"- id={b.doc_id} name={b.meta.get('name')} families={c.info.families} "
            f"language={c.info.language} pages={c.info.page_count} version={b.version} "
            f"sections={len(c.outline())}")


def _fallback_plan(message: str, docs: list[DocBundle]) -> Plan:
    fams = sorted({f for d in docs for f in d.canon.info.families})
    agents = eligible_agents(fams)
    low = message.lower()
    if any(t in low for t in TRIVIAL) or not agents:
        return Plan(strategy="direct", complexity="simple", rationale="fallback: trivial/no agent")
    return Plan(strategy="single_agent", complexity="medium", rationale="fallback plan",
                tasks=[PlanTask(agent=agents[0].name, goal=message, document_ids=[docs[0].doc_id])])


def _guard(plan: Plan, message: str, docs: list[DocBundle]) -> Plan:
    """Deterministic guardrails over the LLM plan."""
    ids = {d.doc_id for d in docs}
    fams = sorted({f for d in docs for f in d.canon.info.families})
    allowed = {a.name for a in eligible_agents(fams)}
    if any(t in message.lower() for t in TRIVIAL):
        plan = Plan(strategy="direct", complexity="simple", rationale="trivial request: no sub-agent")
    tasks = []
    for t in plan.tasks[:MAX_PLAN_TASKS]:
        if t.agent in AGENT_REGISTRY and t.agent in allowed:
            tasks.append(PlanTask(agent=t.agent, goal=t.goal or message,
                                  document_ids=[i for i in t.document_ids if i in ids] or [docs[0].doc_id]))
    if plan.strategy != "direct" and not tasks:
        return _fallback_plan(message, docs)
    if plan.strategy == "direct":
        return Plan(strategy="direct", complexity="simple", rationale=plan.rationale)
    if plan.strategy == "single_agent" and len(tasks) > 1:
        tasks = tasks[:1]
    return Plan(strategy=plan.strategy, complexity=plan.complexity, rationale=plan.rationale, tasks=tasks)


class Orchestrator:
    def __init__(self, deps: Deps):
        self.deps = deps
        self.graph = self._build()

    # ------------------------------------------------------------------ helpers
    def _tools_for(self, spec: AgentSpec, bundle: DocBundle, agent_task_id: str | None
                   ) -> tuple[list[BaseTool], ToolContext]:
        d = self.deps
        ctx = ToolContext(
            doc_id=bundle.doc_id, version=bundle.version, canon=bundle.canon, doc_meta=bundle.meta,
            task_id=agent_task_id or d.root_task_id, agent=spec.name, emit=d.emit,
            create_proposal=d.create_proposal,
            create_finding=lambda p: d.create_finding(bundle.doc_id, p, agent_task_id or d.root_task_id, spec.name))
        all_tools = {**build_document_tools(ctx), **build_dataset_tools(ctx)}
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
        catalog = [a.catalog_entry() for a in eligible_agents(
            sorted({f for x in docs for f in x.canon.info.families}))]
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
                msg += f"\n\nYour previous reply was invalid ({str(exc)[:200]}). Reply with ONLY valid JSON."
        plan = _guard(plan or _fallback_plan(s["message"], docs), s["message"], docs)
        d.emit("plan_created", {"plan": plan.model_dump()})
        return {"plan": plan}

    def _route(self, s: _State) -> str:
        return "direct" if s["plan"].strategy == "direct" else "delegate"

    async def _direct(self, s: _State) -> dict:
        d = self.deps
        bundle = s["docs"][0]
        d.emit("agent_started", {"agent": "direct", "goal": s["message"]})
        res = await self._runner(DIRECT_SPEC, bundle, None).run(
            f"Document {bundle.doc_id} (v{bundle.version}).\nQuestion: {s['message']}")
        d.emit("agent_completed", {"agent": "direct", "exit_reason": res.exit_reason})
        return {"answer": res.text or "(pas de réponse)", "results": []}

    async def _delegate(self, s: _State) -> dict:
        d, results = self.deps, []
        by_id = {b.doc_id: b for b in s["docs"]}
        for task in s["plan"].tasks:  # sequential; parallel fan-out arrives with stage 6
            if d.is_cancelled():
                break
            spec = AGENT_REGISTRY[task.agent]
            bundle = by_id[task.document_ids[0]]
            child = d.start_child(spec.name, task.goal, bundle.doc_id)
            d.emit("agent_started", {"agent": spec.name, "goal": task.goal, "task_id": child,
                                     "document_id": bundle.doc_id})
            runner = self._runner(spec, bundle, child or None)
            goal = (f"CONTEXT: document id={bundle.doc_id}, name={bundle.meta.get('name')}, "
                    f"version={bundle.version}. You know nothing of the prior conversation.\n"
                    f"TASK: {task.goal}")
            if spec.output_schema:
                sr = await run_structured(runner, goal, spec.output_schema)
                summary = sr.value.summary if sr.value else sr.raw
                run, valid = sr.run, sr.schema_valid
            else:
                run = await runner.run(goal)
                summary, valid = run.text, True
            d.finish_child(child, run, summary)
            d.emit("agent_completed", {"agent": spec.name, "task_id": child, "exit_reason": run.exit_reason,
                                       "schema_valid": valid, "summary": summary[:500]})
            results.append({"agent": spec.name, "summary": summary, "exit_reason": run.exit_reason,
                            "error": run.error})
        return {"results": results}

    async def _respond(self, s: _State) -> dict:
        if s.get("answer"):
            return {}
        parts = []
        for r in s.get("results", []):
            line = r["summary"].strip() or "(aucun résumé)"
            if r["exit_reason"] != "completed":
                line += f"\n[Attention: l'agent s'est arrêté ({r['exit_reason']}" + (
                    f": {r['error']}" if r["error"] else "") + ")]"
            parts.append(line)
        return {"answer": "\n\n".join(parts) or "Aucun résultat."}

    # ------------------------------------------------------------------ graph
    def _build(self):
        g = StateGraph(_State)
        g.add_node("plan", self._plan)
        g.add_node("direct", self._direct)
        g.add_node("delegate", self._delegate)
        g.add_node("respond", self._respond)
        g.add_edge(START, "plan")
        g.add_conditional_edges("plan", self._route, {"direct": "direct", "delegate": "delegate"})
        g.add_edge("direct", "respond")
        g.add_edge("delegate", "respond")
        g.add_edge("respond", END)
        return g.compile()

    async def run(self, message: str, doc_ids: list[str], history: list[dict] | None = None) -> dict:
        docs = [self.deps.load_doc(i) for i in doc_ids]
        out = await self.graph.ainvoke({"message": message, "history": history or [], "docs": docs})
        return {"answer": out["answer"], "plan": out["plan"].model_dump(),
                "results": out.get("results", [])}
