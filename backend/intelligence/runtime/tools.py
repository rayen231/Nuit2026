"""Tool-call hardening for weak/free-tier models (ported ideas from Hermes' conversation loop).

- repair tool names (case/hyphen/space/namespace) and suggest "did you mean"
- uniquify duplicate tool-call ids; convert unparseable calls into marked invalid calls
- coerce arguments against the JSON schema ("42" -> 42, JSON strings -> lists, scalar -> [scalar])
- refuse calls with missing required args BEFORE running ("The tool was NOT invoked")
- run valid calls of a mixed batch, error only the invalid ones; dedupe identical calls
- every tool_call id always gets exactly one ToolMessage (pairing invariant)
"""
import asyncio
import difflib
import json
import re
import uuid
from dataclasses import dataclass, field
from typing import Any

from langchain_core.messages import AIMessage, ToolMessage
from langchain_core.tools import BaseTool

MAX_RESULT_CHARS = 6000
TOOL_TIMEOUT_S = 60.0


def _norm(name: str) -> str:
    return re.sub(r"[\s\-]+", "_", name.strip().rsplit(".", 1)[-1]).lower()


def resolve_name(name: str, tools: dict[str, BaseTool]) -> tuple[str | None, str]:
    """Return (canonical name | None, hint)."""
    if name in tools:
        return name, ""
    folded = {_norm(n): n for n in tools}
    if _norm(name) in folded:
        return folded[_norm(name)], ""
    close = difflib.get_close_matches(_norm(name), list(folded), n=1, cutoff=0.7)
    hint = f" Did you mean '{folded[close[0]]}'?" if close else ""
    return None, f"Unknown tool '{name}'.{hint} Available tools: {', '.join(sorted(tools))}"


def schema_of(tool: BaseTool) -> dict:
    try:
        return tool.get_input_jsonschema()
    except Exception:  # noqa: BLE001
        model = getattr(tool, "args_schema", None)
        return model.model_json_schema() if model else {"properties": {}}


def _coerce(value: Any, schema: dict) -> Any:
    if "anyOf" in schema:
        for sub in schema["anyOf"]:
            if sub.get("type") == "null":
                continue
            out = _coerce(value, sub)
            if out is not value or _fits(out, sub):
                return out
        return value
    t = schema.get("type")
    if t in ("integer", "number") and isinstance(value, str):
        try:
            f = float(value.strip().replace(",", "."))
            return int(f) if t == "integer" and f == int(f) else f
        except ValueError:
            return value
    if t == "boolean" and isinstance(value, str):
        low = value.strip().lower()
        return True if low in ("true", "yes", "1") else False if low in ("false", "no", "0") else value
    if t == "array":
        if isinstance(value, str):
            try:
                loaded = json.loads(value)
                value = loaded if isinstance(loaded, list) else [loaded]
            except ValueError:
                return [value]
        elif not isinstance(value, list):
            value = [value]
        items = schema.get("items")
        return [_coerce(v, items) for v in value] if items else value
    if t == "object":
        if isinstance(value, str):
            try:
                loaded = json.loads(value)
                if isinstance(loaded, dict):
                    value = loaded
            except ValueError:
                return value
        if isinstance(value, dict) and (props := schema.get("properties")):
            return {k: _coerce(v, props[k]) if k in props else v for k, v in value.items()}
    return value


def _fits(value: Any, schema: dict) -> bool:
    t = schema.get("type")
    return {"integer": isinstance(value, int), "number": isinstance(value, int | float),
            "boolean": isinstance(value, bool), "array": isinstance(value, list),
            "object": isinstance(value, dict), "string": isinstance(value, str)}.get(t, True)


def coerce_args(schema: dict, args: dict) -> tuple[dict, list[str]]:
    props = schema.get("properties", {})
    out, dropped = {}, []
    for k, v in (args or {}).items():
        if k in props:
            out[k] = _coerce(v, props[k])
        elif props:
            dropped.append(k)
        else:
            out[k] = v
    return out, dropped


def missing_required(schema: dict, args: dict) -> list[str]:
    return [r for r in schema.get("required", []) if r not in args]


def cap_result(text: str, limit: int = MAX_RESULT_CHARS) -> str:
    if len(text) <= limit:
        return text
    head = int(limit * 0.75)
    return f"{text[:head]}\n...[truncated {len(text) - limit} chars]...\n{text[-(limit - head):]}"


# ---- normalising the model's message before it enters the state ---------------------------
def normalize_ai_message(ai: AIMessage, tools: dict[str, BaseTool]) -> AIMessage:
    """Uniquify ids, repair names, and turn unparseable calls into marked invalid calls."""
    seen: set[str] = set()
    calls, invalid = [], dict(ai.additional_kwargs.get("invalid_calls", {}))

    def fresh_id(raw: str | None) -> str:
        cid = raw or ""
        if not cid or cid in seen:
            cid = f"call_{uuid.uuid4().hex[:8]}"
        seen.add(cid)
        return cid

    for c in ai.tool_calls:
        cid = fresh_id(c.get("id"))
        name, _ = resolve_name(c["name"], tools)
        calls.append({"name": name or c["name"], "args": c.get("args") or {}, "id": cid,
                      "type": "tool_call"})
    for ic in ai.invalid_tool_calls:
        cid = fresh_id(ic.get("id"))
        calls.append({"name": ic.get("name") or "unknown", "args": {}, "id": cid,
                      "type": "tool_call"})
        invalid[cid] = (ic.get("args") or "", ic.get("error") or "unparseable arguments")
    kwargs = {**ai.additional_kwargs}
    if invalid:
        kwargs["invalid_calls"] = invalid
    return AIMessage(content=ai.content, tool_calls=calls, additional_kwargs=kwargs,
                     response_metadata=ai.response_metadata, usage_metadata=ai.usage_metadata,
                     id=ai.id)


def truncated_args(ai: AIMessage) -> bool:
    """True when an invalid call's raw args look cut off (not ending in } or ])."""
    return any(
        not str(raw).rstrip().endswith(("}", "]")) for raw, _ in
        ai.additional_kwargs.get("invalid_calls", {}).values()
    ) or any(not str(ic.get("args") or "").rstrip().endswith(("}", "]"))
             for ic in ai.invalid_tool_calls)


# ---- execution -------------------------------------------------------------------------------
@dataclass
class ToolRound:
    messages: list[ToolMessage]
    valid: int = 0
    invalid: int = 0
    events: list[dict] = field(default_factory=list)


async def execute_round(
    ai: AIMessage, tools: dict[str, BaseTool], emit=None, timeout: float = TOOL_TIMEOUT_S,
    max_result_chars: int = MAX_RESULT_CHARS,
) -> ToolRound:
    invalid_marks: dict[str, tuple[str, str]] = ai.additional_kwargs.get("invalid_calls", {})
    results: dict[str, ToolMessage] = {}
    runnable: list[tuple[str, str, dict, BaseTool]] = []

    def err(cid: str, name: str, text: str) -> None:
        results[cid] = ToolMessage(content=text, tool_call_id=cid, name=name, status="error")

    for call in ai.tool_calls:
        cid, name = call["id"], call["name"]
        if cid in invalid_marks:
            err(cid, name, "Error: Invalid JSON arguments for this call. The tool was NOT invoked. "
                           "For tools with no required parameters, use {}. Please retry with valid JSON.")
            continue
        canonical, hint = resolve_name(name, tools)
        if canonical is None:
            err(cid, name, f"Error: {hint}")
            continue
        tool = tools[canonical]
        schema = schema_of(tool)
        args, dropped = coerce_args(schema, call.get("args") or {})
        missing = missing_required(schema, args)
        if missing:
            valid = ", ".join(schema.get("properties", {}))
            err(cid, canonical, f"Error: {canonical} is missing required argument(s): "
                                f"{', '.join(missing)}. The tool was NOT invoked. Valid parameters: {valid}")
            continue
        runnable.append((cid, canonical, args, tool))
        if dropped:
            args["__dropped__"] = dropped  # popped below, used for the warning only

    # dedupe identical calls: run once, share the result
    sig_to_first: dict[str, str] = {}
    unique: list[tuple[str, str, dict, BaseTool]] = []
    alias: dict[str, str] = {}
    for cid, name, args, tool in runnable:
        dropped = args.pop("__dropped__", None)
        sig = name + json.dumps(args, sort_keys=True, default=str)
        if sig in sig_to_first:
            alias[cid] = sig_to_first[sig]
            continue
        sig_to_first[sig] = cid
        unique.append((cid, name, {**args, **({"__dropped__": dropped} if dropped else {})}, tool))

    async def run(cid: str, name: str, args: dict, tool: BaseTool) -> None:
        dropped = args.pop("__dropped__", None)
        if emit:
            emit("tool_called", {"tool": name, "call_id": cid, "args": _preview(args)})
        try:
            out = await asyncio.wait_for(tool.ainvoke(args), timeout)
            text = out if isinstance(out, str) else json.dumps(out, ensure_ascii=False, default=str)
            if dropped:
                text += f"\n[warning: ignored unknown argument(s): {', '.join(dropped)}]"
            results[cid] = ToolMessage(content=cap_result(text, max_result_chars), tool_call_id=cid, name=name)
            if emit:
                emit("tool_result", {"tool": name, "call_id": cid, "error": False,
                                     "preview": cap_result(text, 300)})
        except asyncio.CancelledError:
            raise
        except TimeoutError:
            err(cid, name, f"Error: {name} timed out after {timeout:.0f}s")
        except Exception as exc:  # noqa: BLE001 - tool failures become tool results
            err(cid, name, f"Error: {type(exc).__name__}: {exc}")
            if emit:
                emit("tool_result", {"tool": name, "call_id": cid, "error": True, "preview": str(exc)[:300]})

    await asyncio.gather(*(run(*u) for u in unique))
    for cid, first in alias.items():
        src = results[first]
        results[cid] = ToolMessage(content=src.content, tool_call_id=cid, name=src.name, status=src.status)

    ordered = [results[c["id"]] for c in ai.tool_calls]  # every id answered, in order
    n_err = sum(1 for m in ordered if m.status == "error")
    return ToolRound(ordered, valid=len(ordered) - n_err, invalid=n_err)


def _preview(args: dict) -> dict:
    return {k: (v if len(json.dumps(v, default=str)) < 200 else str(v)[:200] + "…") for k, v in args.items()}
