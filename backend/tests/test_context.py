from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage

from intelligence.runtime.context import (
    est_tokens,
    sanitize_pairs,
    static_summary,
    stub_old_tool_results,
    trim_context,
)

BIG = "x" * 3000


def round_(i: int, body=BIG):
    cid = f"c{i}"
    return [AIMessage(content="", tool_calls=[{"name": "read", "args": {"element_id": f"e{i}"}, "id": cid, "type": "tool_call"}]),
            ToolMessage(content=body, tool_call_id=cid, name="read")]


def convo(rounds=6):
    msgs = [SystemMessage("sys"), HumanMessage("Analyse le rapport")]
    for i in range(rounds):
        msgs += round_(i)
    msgs += [AIMessage("Voilà"), HumanMessage("Merci, et la conclusion ?")]
    return msgs


def test_no_trim_under_threshold():
    msgs = convo(1)
    out, rep = __import__("asyncio").run(trim_context(msgs, 10**6))
    assert out is msgs and rep.stage == "none"


async def test_stubs_first_and_tool_call_args_untouched():
    msgs = convo(4)
    out, rep = await trim_context(msgs, est_tokens(msgs) - 500)
    assert rep.stage == "stubs" and rep.after < rep.before
    tool_bodies = [m.content for m in out if isinstance(m, ToolMessage)]
    assert all(b.startswith("[pruned") for b in tool_bodies)
    calls = [c for m in out if isinstance(m, AIMessage) for c in m.tool_calls]
    assert calls[0]["args"] == {"element_id": "e0"}  # arguments never rewritten


async def test_pending_tool_round_is_spared():
    msgs = [SystemMessage("s"), HumanMessage("q")] + round_(0) + round_(1)
    stubbed, _ = stub_old_tool_results(msgs)
    assert stubbed[3].content.startswith("[pruned") and stubbed[5].content == BIG


async def test_summary_stage_keeps_pairing_and_anchors_last_user():
    msgs = convo(8)

    async def summarizer(text):
        assert "read" in text
        return "Goal: analyser. Findings: e3 contient 12 000."

    out, rep = await trim_context(msgs, 400, summarizer)
    assert rep.stage == "summary" and rep.after < rep.before
    assert isinstance(out[0], SystemMessage) and out[1].content == "Analyse le rapport"
    assert "REFERENCE ONLY" in out[2].content and "12 000" in out[2].content
    assert out[-1].content == "Merci, et la conclusion ?"
    called = {c["id"] for m in out if isinstance(m, AIMessage) for c in m.tool_calls}
    answered = {m.tool_call_id for m in out if isinstance(m, ToolMessage)}
    assert answered <= called <= answered  # no orphans either way


async def test_summarizer_failure_uses_static_fallback():
    async def boom(_):
        raise RuntimeError("429")

    out, rep = await trim_context(convo(8), 400, boom)
    assert rep.stage == "summary" and "Tools already used" in out[2].content


def test_sanitize_removes_orphans_both_ways():
    ai = AIMessage(content="", tool_calls=[{"name": "t", "args": {}, "id": "a", "type": "tool_call"},
                                           {"name": "t", "args": {}, "id": "b", "type": "tool_call"}])
    msgs = [HumanMessage("q"), ai, ToolMessage(content="r", tool_call_id="a", name="t"),
            ToolMessage(content="orphan", tool_call_id="zzz", name="t")]
    out = sanitize_pairs(msgs)
    assert [type(m).__name__ for m in out] == ["HumanMessage", "AIMessage", "ToolMessage"]
    assert [c["id"] for c in out[1].tool_calls] == ["a"]
    assert static_summary(msgs).startswith("Earlier user requests")
