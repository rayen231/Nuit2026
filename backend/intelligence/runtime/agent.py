"""Hardened tool-calling agent as a LangGraph StateGraph.

prepare (budgets, cancel, trim) -> model (retry/fallback/empty/invalid-JSON/overflow handling)
-> tools (validated, parallel, every call answered) -> prepare ... -> END.
Agents only receive the tools they are given (allowlists are enforced by the caller/registry).
"""
import json
import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Annotated, Any, TypedDict

from langchain_core.messages import (
    AIMessage,
    BaseMessage,
    HumanMessage,
    SystemMessage,
    ToolMessage,
)
from langchain_core.tools import BaseTool
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import REMOVE_ALL_MESSAGES, RemoveMessage, add_messages
from pydantic import BaseModel, ValidationError

from app.llm.chain import ContextOverflow, ModelCallError, ModelChain, text_of
from app.llm.errors import Reason
from intelligence.runtime.context import SUMMARY_INSTRUCTIONS, Summarizer, est_tokens, trim_context
from intelligence.runtime.tools import execute_round, normalize_ai_message, truncated_args

WRAP_UP_NOTE = ("\n\n[Budget notice: you are close to your step/time budget. Stop exploring and "
                "give your final answer now.]")
FORCE_FINAL = ("Your step/time budget is exhausted. Answer NOW with what you have gathered. "
               "Do not call any tool.")
BARE_NUDGE = ("Write your final answer now as plain text (if an output contract was given: one fenced "
              "json code block). This is NOT a tool call; do not call any tool.")
EMPTY_NUDGE = "Continue: give your final answer or call a tool. Do not reply with an empty message."


@dataclass
class AgentLimits:
    max_iterations: int = 12
    max_seconds: float = 180.0
    trim_threshold_tokens: int = 12_000
    json_retries: int = 3
    empty_retries: int = 1
    max_strikes: int = 3
    max_compress_attempts: int = 3
    tool_timeout: float = 60.0
    max_result_chars: int = 6000


@dataclass
class AgentResult:
    text: str
    messages: list[BaseMessage]
    exit_reason: str  # completed|max_iterations|timeout|cancelled|halted|truncated_tool_args|error
    iterations: int = 0
    truncated: bool = False
    error: str | None = None
    model: str = ""
    tokens: int = 0

    @property
    def ok(self) -> bool:
        return self.exit_reason in ("completed",)


class _State(TypedDict, total=False):
    messages: Annotated[list[BaseMessage], add_messages]
    iterations: int
    strikes: int
    wrap_sent: bool
    exit: str | None
    error: str | None
    ineffective: int
    compress_attempts: int
    started: float
    final: str


@dataclass
class AgentRunner:
    name: str
    system_prompt: str
    chain: ModelChain
    tools: list[BaseTool] = field(default_factory=list)
    limits: AgentLimits = field(default_factory=AgentLimits)
    emit: Callable[[str, dict], None] | None = None
    summarizer: Summarizer | None = None
    is_cancelled: Callable[[], bool] = lambda: False

    def __post_init__(self) -> None:
        self.by_name = {t.name: t for t in self.tools}
        self.graph = self._build()
        self.tokens = 0

    def _say(self, event: str, **payload: Any) -> None:
        if self.emit:
            self.emit(event, {"agent": self.name, **payload})

    # ------------------------------------------------------------------ nodes
    async def _prepare(self, s: _State) -> dict:
        if self.is_cancelled():
            return {"exit": "cancelled"}
        out: dict = {}
        msgs = s["messages"]
        budget = self.limits.trim_threshold_tokens - est_tokens([SystemMessage(self.system_prompt)])
        if s.get("ineffective", 0) < 2 and est_tokens(msgs) > budget:
            new, rep = await trim_context(msgs, budget, self.summarizer)
            if rep.stage != "none":
                self._say("status", kind="context_trim", stage=rep.stage, before=rep.before,
                          after=rep.after)
                out["messages"] = [RemoveMessage(id=REMOVE_ALL_MESSAGES), *new]
                out["ineffective"] = s.get("ineffective", 0) + (0 if rep.effective else 1)
                msgs = new
        it, elapsed = s.get("iterations", 0), time.monotonic() - s["started"]
        near = it >= 0.8 * self.limits.max_iterations or elapsed >= 0.8 * self.limits.max_seconds
        if near and not s.get("wrap_sent") and msgs:
            last = msgs[-1]
            if isinstance(last, ToolMessage):  # one-time wrap-up notice on the newest tool result
                patched = ToolMessage(content=text_of(last.content) + WRAP_UP_NOTE,
                                      tool_call_id=last.tool_call_id, name=last.name,
                                      status=last.status, id=last.id)
                if "messages" in out:  # state is being rewritten wholesale by the trim
                    out["messages"] = [RemoveMessage(id=REMOVE_ALL_MESSAGES), *msgs[:-1], patched]
                else:
                    out["messages"] = [patched]  # same id -> add_messages replaces in place
            out["wrap_sent"] = True
        return out

    async def _call(self, msgs: list[BaseMessage], *, use_tools: bool = True, start_slot: int = 0
                    ) -> AIMessage:
        def delta(t: str) -> None:
            self._say("message_delta", text=t)

        ai = await self.chain.ainvoke(msgs, use_tools=use_tools, on_delta=delta,
                                      start_slot=start_slot)
        self.tokens += (ai.usage_metadata or {}).get("total_tokens", 0) or est_tokens([ai])
        return ai

    async def _model(self, s: _State) -> dict:
        if s.get("exit"):
            return {}
        if self.is_cancelled():
            return {"exit": "cancelled"}
        it = s.get("iterations", 0)
        elapsed = time.monotonic() - s["started"]
        msgs = [SystemMessage(self.system_prompt), *s["messages"]]
        if it >= self.limits.max_iterations or elapsed >= self.limits.max_seconds:
            reason = "max_iterations" if it >= self.limits.max_iterations else "timeout"
            try:
                ai = await self._call([*msgs, HumanMessage(FORCE_FINAL)], use_tools=False)
                text = text_of(ai.content) or "(no answer produced within the budget)"
            except (ModelCallError, ContextOverflow) as exc:
                text = "(no answer produced within the budget)"
                self._say("status", kind="forced_final_failed", error=str(exc)[:200])
            return {"exit": reason, "final": text,
                    "messages": [AIMessage(content=text)]}
        empties = invalids = overflow = 0
        start_slot = 0
        bare_retry = False
        while True:
            try:
                ai = await self._call(msgs, start_slot=start_slot)
            except ContextOverflow:
                overflow += 1
                if overflow > self.limits.max_compress_attempts:
                    return {"exit": "error", "error": "context overflow persists after trimming"}
                new, rep = await trim_context(
                    s["messages"], max(est_tokens(s["messages"]) // 2, 500), self.summarizer)
                self._say("status", kind="overflow_recovery", stage=rep.stage)
                msgs = [SystemMessage(self.system_prompt), *new]
                continue
            except ModelCallError as exc:
                if exc.error.reason == Reason.format_error and not bare_retry:
                    # the model tried a malformed/unknown tool call (e.g. Groq 'json'): ask for the
                    # final answer as plain text, tools disabled, on the SAME provider
                    bare_retry = True
                    self._say("status", kind="format_error_bare_retry")
                    try:
                        ai = await self._call([*msgs, HumanMessage(BARE_NUDGE)], use_tools=False)
                    except (ModelCallError, ContextOverflow) as exc2:
                        return {"exit": "error", "error": str(exc2)[:300]}
                    return {"messages": [normalize_ai_message(ai, self.by_name)], "iterations": it + 1}
                return {"exit": "error", "error": exc.error.message[:300]}
            text, has_calls = text_of(ai.content).strip(), bool(ai.tool_calls)
            if ai.invalid_tool_calls and not has_calls:
                if truncated_args(ai):
                    return {"exit": "truncated_tool_args",
                            "error": "model tool-call arguments were cut off (output limit)"}
                invalids += 1
                if invalids <= self.limits.json_retries:
                    self._say("status", kind="invalid_json_retry", attempt=invalids)
                    continue  # silent retry, nothing added to the conversation
            elif not text and not has_calls:
                empties += 1
                if empties <= self.limits.empty_retries:
                    self._say("status", kind="empty_retry")
                    msgs = [*msgs, HumanMessage(EMPTY_NUDGE)]
                    continue
                if empties == self.limits.empty_retries + 1 and len(self.chain.slots) > 1:
                    start_slot = 1
                    self._say("status", kind="empty_fallback")
                    continue
                ai = AIMessage(content="(no answer)")
            ai = normalize_ai_message(ai, self.by_name)
            return {"messages": [ai], "iterations": it + 1}

    async def _tools(self, s: _State) -> dict:
        ai = s["messages"][-1]
        assert isinstance(ai, AIMessage)
        rnd = await execute_round(ai, self.by_name, self.emit and (lambda e, p: self._say(e, **p)),
                                  timeout=self.limits.tool_timeout,
                                  max_result_chars=self.limits.max_result_chars)
        strikes = 0 if rnd.valid else s.get("strikes", 0) + 1
        out: dict = {"messages": rnd.messages, "strikes": strikes}
        if strikes >= self.limits.max_strikes:
            out["exit"] = "halted"
            out["error"] = f"{strikes} consecutive rounds of invalid tool calls"
        return out

    # ------------------------------------------------------------------ graph
    def _build(self):
        g = StateGraph(_State)
        g.add_node("prepare", self._prepare)
        g.add_node("model", self._model)
        g.add_node("tools", self._tools)
        g.add_edge(START, "prepare")
        g.add_edge("prepare", "model")

        def after_model(s: _State) -> str:
            if s.get("exit"):
                return END
            last = s["messages"][-1]
            return "tools" if isinstance(last, AIMessage) and last.tool_calls else END

        g.add_conditional_edges("model", after_model, {"tools": "tools", END: END})
        g.add_conditional_edges("tools", lambda s: END if s.get("exit") else "prepare",
                                {"prepare": "prepare", END: END})
        return g.compile()

    # ------------------------------------------------------------------ public
    async def run(self, user_message: str | list[BaseMessage]) -> AgentResult:
        initial = [HumanMessage(user_message)] if isinstance(user_message, str) else list(user_message)
        state = await self.graph.ainvoke(
            {"messages": initial, "iterations": 0, "strikes": 0, "wrap_sent": False, "exit": None,
             "ineffective": 0, "compress_attempts": 0, "started": time.monotonic()},
            config={"recursion_limit": 4 * self.limits.max_iterations + 20})
        msgs = state["messages"]
        exit_reason = state.get("exit") or "completed"
        text = state.get("final") or next(
            (text_of(m.content) for m in reversed(msgs)
             if isinstance(m, AIMessage) and not m.tool_calls and text_of(m.content).strip()), "")
        return AgentResult(
            text=text, messages=msgs, exit_reason=exit_reason, iterations=state.get("iterations", 0),
            truncated=exit_reason in ("max_iterations", "timeout"), error=state.get("error"),
            model=self.chain.last_slot, tokens=self.tokens)


def make_summarizer(chain: ModelChain) -> Summarizer:
    async def summarize(transcript: str) -> str:
        ai = await chain.ainvoke(
            [SystemMessage(SUMMARY_INSTRUCTIONS), HumanMessage("TURNS TO SUMMARIZE:\n" + transcript)],
            use_tools=False)
        return text_of(ai.content)

    return summarize


# ------------------------------------------------------------------ structured output
def extract_json(text: str) -> Any:
    t = text.strip()
    if m := re.search(r"```(?:json)?\s*(.*?)```", t, re.DOTALL):
        t = m.group(1).strip()
    try:
        return json.loads(t)
    except ValueError:
        pass
    start = min((i for i in (t.find("{"), t.find("[")) if i != -1), default=-1)
    if start == -1:
        raise ValueError("no JSON found")
    opener = t[start]
    closer = "}" if opener == "{" else "]"
    end = t.rfind(closer)
    return json.loads(t[start:end + 1])


def schema_prompt(schema: type[BaseModel]) -> str:
    return ("OUTPUT CONTRACT (machine-validated): when your work is done, write your final answer as "
            "ordinary text containing exactly one fenced code block (three backticks + json) that holds "
            "ONE JSON object matching this JSON Schema. This is plain text, not a tool call:\n"
            + json.dumps(schema.model_json_schema(), ensure_ascii=False))


@dataclass
class StructuredResult:
    value: BaseModel | None
    raw: str
    schema_valid: bool
    errors: list[str]
    run: AgentResult


async def run_structured(runner: AgentRunner, task: str, schema: type[BaseModel]) -> StructuredResult:
    """Run an agent and validate its final output; exactly ONE bounded retry quoting the errors."""
    result = await runner.run(f"{task}\n\n{schema_prompt(schema)}")

    def parse(text: str) -> tuple[BaseModel | None, list[str]]:
        try:
            return schema.model_validate(extract_json(text)), []
        except (ValueError, ValidationError) as exc:
            if isinstance(exc, ValidationError):
                return None, [f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in exc.errors()[:8]]
            return None, [str(exc)]

    value, errors = parse(result.text)
    if value is None and result.exit_reason == "completed":
        retry = await runner.run([
            *result.messages,
            HumanMessage("Your output failed validation:\n- " + "\n- ".join(errors)
                         + "\nReply with the corrected JSON in one fenced json block (plain text, not a tool call).")])
        value, errors = parse(retry.text)
        result = retry
    return StructuredResult(value, result.text, value is not None, errors, result)
