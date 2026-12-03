import json

from langchain_core.messages import AIMessage
from langchain_core.tools import tool

from intelligence.runtime.tools import (
    coerce_args,
    execute_round,
    normalize_ai_message,
    schema_of,
    truncated_args,
)

CALLS: list = []


@tool
def get_paragraph(element_id: str, max_chars: int = 100) -> str:
    """Return a paragraph."""
    CALLS.append((element_id, max_chars))
    return f"text of {element_id}"


@tool
def boom(x: str) -> str:
    """Always fails."""
    raise RuntimeError("kaboom")


@tool
def tags(items: list[str]) -> str:
    """Take a list."""
    return ",".join(items)


TOOLS = {t.name: t for t in (get_paragraph, boom, tags)}


def call(name, args, cid):
    return {"name": name, "args": args, "id": cid, "type": "tool_call"}


async def run(*calls, invalid=None):
    ai = AIMessage(content="", tool_calls=list(calls))
    ai = normalize_ai_message(ai, TOOLS)
    return ai, await execute_round(ai, TOOLS)


async def test_pairing_invariant_with_mixed_batch():
    CALLS.clear()
    _, r = await run(call("get_paragraph", {"element_id": "e1"}, "a"),
                      call("nope", {}, "b"), call("boom", {"x": "1"}, "c"))
    assert [m.tool_call_id for m in r.messages] == ["a", "b", "c"]  # every id answered, in order
    assert r.messages[0].content == "text of e1" and r.valid == 1 and r.invalid == 2
    assert r.messages[2].status == "error" and "kaboom" in r.messages[2].content


async def test_name_repair_and_did_you_mean():
    _, r = await run(call("Get-Paragraph", {"element_id": "e2"}, "a"),
                     call("functions.get_paragraph", {"element_id": "e3"}, "b"),
                     call("get_paragrap", {}, "c"))
    assert r.messages[0].content == "text of e2" and r.messages[1].content == "text of e3"
    assert r.messages[0].status != "error"
    assert "get_paragraph" in r.messages[2].content  # unknown name (typo not auto-run) hints


async def test_missing_required_is_refused_before_running():
    CALLS.clear()
    _, r = await run(call("get_paragraph", {}, "a"))
    assert "NOT invoked" in r.messages[0].content and "element_id" in r.messages[0].content
    assert CALLS == []


async def test_arg_coercion_and_unknown_args_dropped_with_warning():
    CALLS.clear()
    _, r = await run(call("get_paragraph", {"element_id": "e1", "max_chars": "42", "junk": 1}, "a"),
                     call("tags", {"items": '["x","y"]'}, "b"), call("tags", {"items": "solo"}, "c"))
    assert CALLS == [("e1", 42)] and "ignored unknown" in r.messages[0].content
    assert r.messages[1].content == "x,y" and r.messages[2].content == "solo"


async def test_duplicate_ids_uniquified_and_identical_calls_deduped():
    CALLS.clear()
    ai, r = await run(call("get_paragraph", {"element_id": "e1"}, "same"),
                      call("get_paragraph", {"element_id": "e1"}, "same"),
                      call("get_paragraph", {"element_id": "e9"}, ""))
    ids = [c["id"] for c in ai.tool_calls]
    assert len(set(ids)) == 3 and all(ids)
    assert len(r.messages) == 3 and CALLS.count(("e1", 100)) == 1  # ran once, shared


async def test_invalid_json_call_marked_and_answered():
    ai = AIMessage(content="", invalid_tool_calls=[
        {"name": "get_paragraph", "args": '{"element_id": "e1"', "id": "z", "error": "bad", "type": "invalid_tool_call"}])
    assert truncated_args(ai)
    ai2 = normalize_ai_message(ai, TOOLS)
    r = await execute_round(ai2, TOOLS)
    assert r.messages[0].tool_call_id == "z" and "Invalid JSON" in r.messages[0].content
    assert ai2.tool_calls[0]["id"] == "z"


def test_coerce_schema_helpers():
    s = schema_of(get_paragraph)
    assert coerce_args(s, {"element_id": "e1", "max_chars": "7"})[0]["max_chars"] == 7
    assert json.dumps(coerce_args(schema_of(tags), {"items": 5})[0]["items"]) == "[5]"


async def test_sum_table_column_excludes_total_row_and_compares():
    from document_engine.canonical import CanonicalDocument, DocumentInfo, ElementBuilder
    from intelligence.tools.documents import ToolContext, build_document_tools
    b = ElementBuilder()
    b.add("table", "", data={"rows": [["Poste", "Montant"], ["Matériel", "12 000"], ["Salaires", "30 000"],
                                      ["Communication", "10 500"], ["Total", "52 500"]]})
    canon = CanonicalDocument(info=DocumentInfo(source_format="md", families=["textual"]), elements=b.elements)
    tools = build_document_tools(ToolContext("d", 0, canon, {}))
    out = json.loads(tools["sum_table_column"].invoke({"element_id": "e0001", "column": 1}))
    assert out["sum"] == 52500 and out["stated_total_row"] == 52500 and out["matches_stated_total"] is True
