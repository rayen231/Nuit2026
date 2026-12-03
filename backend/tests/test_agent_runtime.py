"""Every robustness path of the agent runtime, driven by scripted models (no network)."""
import asyncio

import pytest
from langchain_core.messages import AIMessage, ToolMessage
from langchain_core.tools import tool
from pydantic import BaseModel

from app.llm import chain as chain_mod
from app.llm.chain import Slot
from intelligence.runtime.agent import AgentLimits, AgentRunner, run_structured
from tests.fakes import scripted, tool_call


class Err(Exception):
    def __init__(self, msg, status=None):
        super().__init__(msg)
        self.status_code = status


@tool
def read_paragraph(element_id: str) -> str:
    """Read a paragraph."""
    return f"CONTENT[{element_id}] " + "lorem " * 5


def chain_of(*models, events=None):
    slots = [Slot(f"p{i}:m", m, m) for i, m in enumerate(models)]

    async def no_sleep(_):
        return None

    return chain_mod.ModelChain(slots, emit=(lambda e, p: events.append((e, p))) if events is not None else None,
                                sleep=no_sleep)


def runner(*models, limits=None, tools=(read_paragraph,), events=None, **kw):
    ev = events if events is not None else []
    return AgentRunner("test", "Tu es un agent.", chain_of(*models, events=ev), list(tools),
                       limits or AgentLimits(), emit=lambda e, p: ev.append((e, p)), **kw), ev


@pytest.fixture(autouse=True)
def reset():
    chain_mod._COOLDOWNS.clear()


async def test_basic_tool_loop_completes():
    m = scripted(tool_call("read_paragraph", {"element_id": "e1"}), "Voilà la réponse.")
    r, ev = runner(m)
    res = await r.run("lis e1")
    assert res.exit_reason == "completed" and res.text == "Voilà la réponse." and res.iterations == 2
    assert any(e == "tool_called" for e, _ in ev)
    tool_msg = next(x for x in res.messages if isinstance(x, ToolMessage))
    assert "CONTENT[e1]" in tool_msg.content


async def test_rate_limit_then_fallback_provider_survives():
    primary = scripted(Err("429 RESOURCE_EXHAUSTED retry in 300s", 429))
    fallback = scripted(tool_call("read_paragraph", {"element_id": "e1"}), "Fait.")
    r, ev = runner(primary, fallback)
    res = await r.run("go")
    assert res.exit_reason == "completed" and res.text == "Fait."
    assert any(p.get("kind") == "fallback" for e, p in ev if e == "status")


async def test_unknown_tool_name_gets_hint_and_model_recovers():
    m = scripted(tool_call("read_paragrap", {"element_id": "e1"}), tool_call("read_paragraph", {"element_id": "e1"}, "c2"), "ok")
    r, _ = runner(m)
    res = await r.run("go")
    errors = [x for x in res.messages if isinstance(x, ToolMessage) and x.status == "error"]
    assert errors and "read_paragraph" in errors[0].content and res.exit_reason == "completed"


async def test_truncated_tool_args_ends_partial_without_executing():
    bad = AIMessage(content="", invalid_tool_calls=[{"name": "read_paragraph", "args": '{"element_id": "e1', "id": "x", "error": "cut", "type": "invalid_tool_call"}])
    r, _ = runner(scripted(bad))
    res = await r.run("go")
    assert res.exit_reason == "truncated_tool_args" and not any(isinstance(x, ToolMessage) for x in res.messages)


async def test_malformed_json_retried_silently_then_succeeds():
    bad = AIMessage(content="", invalid_tool_calls=[{"name": "read_paragraph", "args": "{element_id: e1}", "id": "x", "error": "bad", "type": "invalid_tool_call"}])
    m = scripted(bad, bad, tool_call("read_paragraph", {"element_id": "e1"}), "fini")
    r, ev = runner(m)
    res = await r.run("go")
    assert res.exit_reason == "completed" and len([e for e, p in ev if p.get("kind") == "invalid_json_retry"]) == 2
    assert not any("Invalid JSON" in str(x.content) for x in res.messages)  # nothing polluted the chat


async def test_empty_response_nudged_once_then_recovers():
    m = scripted("", "Réponse après relance.")
    r, ev = runner(m)
    res = await r.run("go")
    assert res.text == "Réponse après relance." and any(p.get("kind") == "empty_retry" for e, p in ev if e == "status")


async def test_empty_twice_uses_fallback_provider():
    primary = scripted("", "")
    fallback = scripted("Réponse de secours.")
    r, _ = runner(primary, fallback)
    assert (await r.run("go")).text == "Réponse de secours."


async def test_iteration_budget_wrap_up_notice_and_forced_final():
    loop = [tool_call("read_paragraph", {"element_id": f"e{i}"}, f"c{i}") for i in range(5)]
    m = scripted(*loop, "Réponse finale forcée.")  # 6th call is the forced no-tools answer
    r, _ = runner(m, limits=AgentLimits(max_iterations=5))
    res = await r.run("go")
    assert res.exit_reason == "max_iterations" and res.truncated and res.text == "Réponse finale forcée."
    assert any("Budget notice" in str(x.content) for x in res.messages if isinstance(x, ToolMessage))


async def test_three_all_invalid_rounds_halt_the_turn():
    m = scripted(*[tool_call("nope", {}, f"c{i}") for i in range(5)])
    r, _ = runner(m)
    res = await r.run("go")
    assert res.exit_reason == "halted" and "consecutive" in res.error


async def test_context_overflow_triggers_trim_and_retry():
    big = [tool_call("read_paragraph", {"element_id": f"e{i}"}, f"c{i}") for i in range(3)]
    m = scripted(*big, Err("maximum context length is 8192 tokens", 400), "Après réduction.")
    r, ev = runner(m)
    res = await r.run("go")
    assert res.text == "Après réduction." and any(p.get("kind") == "overflow_recovery" for e, p in ev if e == "status")


async def test_cancel_flag_stops_before_model_call():
    m = scripted("never")
    r, _ = runner(m, is_cancelled=lambda: True)
    res = await r.run("go")
    assert res.exit_reason == "cancelled" and m.calls == []


async def test_task_cancellation_propagates():
    from langchain_core.runnables import RunnableLambda
    started = asyncio.Event()

    async def slow(_):
        started.set()
        await asyncio.sleep(30)
        return AIMessage(content="late")

    r, _ = runner(RunnableLambda(lambda v: v, afunc=slow))
    task = asyncio.create_task(r.run("go"))
    await started.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task


class Finding(BaseModel):
    description: str
    severity: str


async def test_structured_output_one_bounded_retry():
    m = scripted('{"description": "x"}', '```json\n{"description": "Total incohérent", "severity": "high"}\n```')
    r, _ = runner(m)
    out = await run_structured(r, "analyse", Finding)
    assert out.schema_valid and out.value.severity == "high"


async def test_structured_output_gives_raw_text_when_still_invalid():
    m = scripted("pas du json", "toujours pas")
    r, _ = runner(m)
    out = await run_structured(r, "analyse", Finding)
    assert not out.schema_valid and out.raw == "toujours pas" and out.errors


async def test_malformed_tool_call_error_retries_bare_on_same_provider_without_fallback():
    primary = scripted(Err("Tool call validation failed: attempted to call tool 'json' which was not in request.tools", 400),
                       '{"summary": "réponse finale"}')
    fallback = scripted("must-not-run")
    r, ev = runner(primary, fallback)
    res = await r.run("go")
    assert res.exit_reason == "completed" and res.text == '{"summary": "réponse finale"}'
    assert fallback.calls == [] and any(p.get("kind") == "format_error_bare_retry" for e, p in ev if e == "status")
