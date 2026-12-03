"""Read-only document tools + propose_*/report_finding for agents.

No tool here can modify a document. Proposals/findings go through the backend services, which
validate them; `original` text and evidence locations are verified server-side.
"""
import json
import re
import unicodedata
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from langchain_core.tools import BaseTool, tool
from pydantic import BaseModel, Field

from document_engine.canonical import CanonicalDocument, element_text, section_span

CIRCUIT_LIMIT = 3


@dataclass
class ToolContext:
    doc_id: str
    version: int
    canon: CanonicalDocument
    doc_meta: dict
    task_id: str | None = None
    agent: str = "agent"
    create_proposal: Callable[[dict], dict] | None = None  # takes a ProposalCreate-shaped dict
    create_finding: Callable[[dict], dict] | None = None
    emit: Callable[[str, dict], None] | None = None
    bundles: dict | None = None  # multi-document tasks: document id -> DocBundle
    facts_for: Callable[[str], list] | None = None
    get_asset: Callable[[str], tuple[bytes, str] | None] | None = None  # element id -> (bytes, mime)
    vision_ask: Callable[[bytes, str, str], Awaitable[str]] | None = None
    consecutive_failures: int = field(default=0, init=False)

    def say(self, event: str, **payload: Any) -> None:
        if self.emit:
            self.emit(event, {"agent": self.agent, **payload})


class Evidence(BaseModel):
    element_id: str = Field(description="Existing element id, e.g. e0012")
    quote: str = Field(description="Text copied EXACTLY from that element")
    explanation: str = ""


def _fold(s: str) -> str:
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode()).lower()


def _el(e) -> dict:
    d = {"id": e.id, "type": e.type, "text": e.content, "page": e.source.page}
    if e.level:
        d["level"] = e.level
    return d


def _js(v: Any) -> str:
    return json.dumps(v, ensure_ascii=False)


def guarded(ctx: ToolContext, fn: Callable[[], dict]) -> str:
    """Circuit breaker: after 3 consecutive failed propose/report calls, hard stop."""
    if ctx.consecutive_failures >= CIRCUIT_LIMIT:
        return ("STOP: too many consecutive invalid proposal/finding calls. Do not call these "
                "tools again; summarise what you found and finish.")
    try:
        out = fn()
        ctx.consecutive_failures = 0
        return _js(out)
    except Exception as exc:  # noqa: BLE001 - surfaced to the model as a recoverable error
        ctx.consecutive_failures += 1
        tail = " (repeat failures will stop this tool)" if ctx.consecutive_failures == CIRCUIT_LIMIT - 1 else ""
        return f"Error: {getattr(exc, 'message', None) or exc}{tail}"


def build_document_tools(ctx: ToolContext) -> dict[str, BaseTool]:
    canon = ctx.canon

    def guarded_(fn: Callable[[], dict]) -> str:
        return guarded(ctx, fn)

    @tool
    def get_document_info() -> str:
        """Document metadata and outline (headings with ids). Call this first."""
        return _js({
            "name": ctx.doc_meta.get("name"), "version": ctx.version,
            "language": canon.info.language, "families": canon.info.families,
            "page_count": canon.info.page_count, "element_count": len(canon.elements),
            "title": canon.info.title,
            "outline": [{"id": h.id, "level": h.level, "title": h.content, "page": h.source.page}
                        for h in canon.outline()]})

    @tool
    def read_section(heading_id: str, max_chars: int = 6000) -> str:
        """Read all elements of the section starting at a heading id (heading + its content)."""
        idx = next((i for i, e in enumerate(canon.elements) if e.id == heading_id), None)
        if idx is None:
            return f"Error: element '{heading_id}' not found. Use get_document_info for valid ids."
        out, used = [], 0
        for e in canon.elements[idx:section_span(canon.elements, idx)]:
            d = _el(e)
            used += len(d["text"])
            if used > max_chars:
                out.append({"note": "truncated; call read_element for the rest"})
                break
            out.append(d)
        return _js(out)

    @tool
    def read_element(element_id: str) -> str:
        """Read one element (paragraph, heading, list item or table) by id."""
        e = canon.by_id(element_id)
        if e is None:
            return f"Error: element '{element_id}' not found."
        d = _el(e)
        if e.type == "table":
            d["rows"] = e.data.get("rows")
        return _js(d)

    @tool
    def search_document(query: str, max_results: int = 8) -> str:
        """Accent/case-insensitive keyword search. Returns element ids with snippets."""
        q = _fold(query)
        hits = []
        for e in canon.elements:
            f = _fold(element_text(e))
            if q and q in f:
                pos = f.index(q)
                full = element_text(e)
                hits.append({"id": e.id, "type": e.type, "page": e.source.page,
                             "snippet": full[max(0, pos - 60):pos + len(query) + 60]})
            if len(hits) >= max_results:
                break
        return _js({"query": query, "matches": hits})

    @tool
    def get_table(element_id: str) -> str:
        """Return a table element as rows (list of lists of strings)."""
        e = canon.by_id(element_id)
        if e is None or e.type != "table":
            return f"Error: '{element_id}' is not a table element."
        return _js({"id": e.id, "rows": e.data.get("rows"), "page": e.source.page})

    @tool
    def sum_table_column(element_id: str, column: int, skip_header: bool = True) -> str:
        """Deterministically sum a numeric table column (0-based). Use for checking totals."""
        e = canon.by_id(element_id)
        if e is None or e.type != "table":
            return f"Error: '{element_id}' is not a table element."
        total, used, stated_total = 0.0, [], None
        rows = e.data.get("rows", [])[1 if skip_header else 0:]
        for r in rows:
            if column >= len(r):
                continue
            is_total_row = bool(r) and re.match(r"\s*(total|sous-total|somme)\b", r[0], re.IGNORECASE)
            raw = re.sub(r"[^\d,.\-]", "", r[column].replace(" ", "")).replace(",", ".")
            try:
                value = float(raw)
            except ValueError:
                continue
            if is_total_row:
                stated_total = value  # reported separately, never added to the sum
                continue
            used.append((r[0], value))
            total += value
        return _js({"sum": total, "rows_used": used, "stated_total_row": stated_total,
                    "matches_stated_total": None if stated_total is None else abs(total - stated_total) < 0.005})

    @tool
    def report_finding(finding_type: str, severity: str, description: str,
                       evidence: list[Evidence], confidence: float | None = None) -> str:
        """Record an evidence-backed finding. Every evidence quote must be copied verbatim.
        finding_type: contradiction|missing_info|clarity|language|structure|data_quality|completeness|
        unsupported_claim|prompt_injection|other. severity: low|medium|high."""
        def go() -> dict:
            f = ctx.create_finding({
                "finding_type": finding_type, "severity": severity, "description": description,
                "evidence": [e.model_dump() for e in evidence], "confidence": confidence})
            ctx.say("finding_created", finding_id=f["id"], finding_type=f["finding_type"],
                    severity=f["severity"], description=f["description"])
            return {"finding_id": f["id"], "status": "recorded"}
        return guarded_(go)

    def _propose(op: str, target: dict, alts: list[Any], rationale: str,
                 evidence: list[Evidence] | None, confidence: float | None = None) -> dict:
        p = ctx.create_proposal({
            "document_id": ctx.doc_id, "base_version": ctx.version, "operation": op,
            "target": target, "alternatives": [{"content": a} for a in alts],
            "rationale": rationale, "confidence": confidence, "task_id": ctx.task_id,
            "evidence": [{"source_id": ctx.doc_id, "location": ctx.canon.by_id(e.element_id).source.locator
                          if ctx.canon.by_id(e.element_id) else e.element_id,
                          "explanation": e.explanation or e.quote} for e in (evidence or [])]})
        ctx.say("proposal_created", proposal_id=p["id"], operation=op, target=target,
                fact_preservation=p["validation"]["fact_preservation"],
                alternatives=len(p["alternatives"]))
        return {"proposal_id": p["id"], "status": p["status"],
                "fact_preservation": p["validation"]["fact_preservation"],
                "issues": p["validation"]["issues"]}

    @tool
    def propose_replace_paragraph(element_id: str, alternatives: list[str], rationale: str,
                                  evidence: list[Evidence] | None = None) -> str:
        """Propose 2-3 alternative replacement texts for a paragraph/heading/list item.
        You never change the document; a human reviews the proposal."""
        return guarded_(lambda: _propose("replace_paragraph", {"element_id": element_id},
                                        alternatives, rationale, evidence))

    @tool
    def propose_insert_section(heading: str, paragraphs: list[str], rationale: str,
                               after_element_id: str | None = None, level: int = 2) -> str:
        """Propose inserting a new section (heading + paragraphs) after an element/section."""
        return guarded_(lambda: _propose(
            "insert_section", {"after_element_id": after_element_id},
            [{"heading": heading, "level": level, "paragraphs": paragraphs}], rationale, None))

    @tool
    def propose_delete_section(element_id: str, rationale: str) -> str:
        """Propose deleting an element, or a whole section when given a heading id."""
        return guarded_(lambda: _propose("delete_section", {"element_id": element_id}, [{}],
                                        rationale, None))

    tools = [get_document_info, read_section, read_element, search_document, get_table,
             sum_table_column, report_finding, propose_replace_paragraph, propose_insert_section,
             propose_delete_section]
    return {t.name: t for t in tools}
