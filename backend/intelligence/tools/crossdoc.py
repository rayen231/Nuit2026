"""Cross-document tools: read any document of the task, compare extracted facts deterministically,
search the collection, verify references; propose fixes in either document (propose-only)."""
import json
import re
from typing import Any

from langchain_core.tools import BaseTool, tool
from pydantic import BaseModel

from document_engine.canonical import element_text, section_span
from document_engine.facts import compare_facts, fold
from intelligence.tools.datasets import CellChangeIn
from intelligence.tools.documents import Evidence, ToolContext, guarded


class XEvidence(Evidence):
    document_id: str


def _js(v: Any) -> str:
    return json.dumps(v, ensure_ascii=False, default=str)


def build_crossdoc_tools(ctx: ToolContext) -> dict[str, BaseTool]:
    bundles = ctx.bundles or {}

    def bundle(document_id: str):
        b = bundles.get(document_id)
        if b is None:
            raise ValueError(f"Unknown document '{document_id}'. Documents: {', '.join(bundles)}")
        return b

    def safe(fn):
        try:
            return _js(fn())
        except Exception as exc:  # noqa: BLE001 - recoverable error for the model
            return f"Error: {exc}"

    @tool
    def list_documents() -> str:
        """The documents of this task: id, name, families, version, language, outline size."""
        return _js([{"document_id": i, "name": b.meta.get("name"), "families": b.canon.info.families,
                     "version": b.version, "language": b.canon.info.language,
                     "headings": [h.content for h in b.canon.outline()][:12], "elements": len(b.canon.elements)}
                    for i, b in bundles.items()])

    @tool
    def read_element_x(document_id: str, element_id: str) -> str:
        """Read one element (paragraph, heading, table with rows, field, image description) of a document."""
        def go():
            e = bundle(document_id).canon.by_id(element_id)
            if e is None:
                raise ValueError(f"element '{element_id}' not found in {document_id}")
            d = {"document_id": document_id, "id": e.id, "type": e.type, "text": element_text(e), "page": e.source.page,
                 "location": e.source.locator}
            if e.type == "table":
                d["rows"] = e.data.get("rows")
            return d
        return safe(go)

    @tool
    def read_section_x(document_id: str, heading_id: str, max_chars: int = 5000) -> str:
        """Read a section (heading + its content) of a document."""
        def go():
            els = bundle(document_id).canon.elements
            i = next((k for k, e in enumerate(els) if e.id == heading_id), None)
            if i is None:
                raise ValueError(f"heading '{heading_id}' not found in {document_id}")
            out, used = [], 0
            for e in els[i:section_span(els, i)]:
                used += len(e.content)
                if used > max_chars:
                    break
                out.append({"id": e.id, "type": e.type, "text": element_text(e)})
            return out
        return safe(go)

    @tool
    def search_document_collection(query: str, max_results: int = 12) -> str:
        """Accent/case-insensitive keyword search across ALL documents of the task (with exact source refs)."""
        q = fold(query)
        hits = []
        for did, b in bundles.items():
            for e in b.canon.elements:
                text = element_text(e)
                if q and q in fold(text):
                    pos = fold(text).index(q)
                    hits.append({"document_id": did, "document": b.meta.get("name"), "element_id": e.id,
                                 "type": e.type, "location": e.source.locator,
                                 "snippet": text[max(0, pos - 60):pos + len(query) + 60]})
        return _js({"query": query, "matches": hits[:max_results]})

    @tool
    def compare_extracted_facts(document_a: str, document_b: str, only_conflicts: bool = True) -> str:
        """DETERMINISTIC comparison of labelled numbers/dates/amounts between two documents. Each match
        has both source elements and quotes. Conflicts = same thing, different value. Prefer this to reading."""
        def go():
            a, b = bundle(document_a), bundle(document_b)
            fa, fb = ctx.facts_for(document_a), ctx.facts_for(document_b)
            ms = compare_facts(fa, fb)
            shown = [m for m in ms if not m.agree] if only_conflicts else ms
            return {"document_a": document_a, "document_b": document_b, "pairs_compared": len(ms),
                    "conflicts": sum(1 for m in ms if not m.agree), "agreements": sum(1 for m in ms if m.agree),
                    "matches": [{**m.to_dict(), "a_document": a.meta.get("name"), "b_document": b.meta.get("name")}
                                for m in shown][:40],
                    "note": "Verify each conflict by reading both elements before reporting it; matches are label-based."}
        return safe(go)

    @tool
    def verify_cross_document_references(document_id: str) -> str:
        """Find references to other documents/annexes in a document and check they exist in this task."""
        def go():
            b = bundle(document_id)
            others = {i: o for i, o in bundles.items() if i != document_id}
            names = {i: re.sub(r"\.[^.]+$", "", str(o.meta.get("name", ""))).lower() for i, o in others.items()}
            refs = []
            for e in b.canon.elements:
                text = element_text(e)
                for m in re.finditer(r"(?i)\b(?:voir|cf\.?|ci-joint[e]?|en annexe|annexe\s*\w*|tableau budg[ée]taire|"
                                     r"fichier|document)\b[^.\n]{0,80}", text):
                    resolved = [i for i, n in names.items() if n and any(w in fold(m.group(0)) for w in fold(n).split("_") if len(w) > 3)]
                    refs.append({"element_id": e.id, "reference": m.group(0).strip(), "resolved_to": resolved})
            return {"document_id": document_id, "references": refs[:30],
                    "unresolved": [r for r in refs if not r["resolved_to"]][:20]}
        return safe(go)

    @tool
    def report_cross_finding(finding_type: str, severity: str, description: str, evidence: list[XEvidence],
                             confidence: float | None = None) -> str:
        """Record a finding backed by evidence from SEVERAL documents. Each evidence item must give
        document_id, element_id and a quote copied verbatim from that element.
        finding_type: contradiction|missing_info|unsupported_claim|data_quality|other. severity: low|medium|high."""
        def go() -> dict:
            f = ctx.create_finding({"finding_type": finding_type, "severity": severity, "description": description,
                                    "dimension": "consistency", "confidence": confidence,
                                    "evidence": [e.model_dump() for e in evidence]})
            ctx.say("finding_created", finding_id=f["id"], finding_type=f["finding_type"], severity=f["severity"],
                    description=f["description"])
            return {"finding_id": f["id"], "status": "recorded"}
        return guarded(ctx, go)

    def _proposal(document_id: str, op: str, target: dict, alts: list[Any], rationale: str,
                  sources: list[XEvidence] | None) -> dict:
        b = bundle(document_id)
        ev = [{"source_id": s.document_id, "location": (bundle(s.document_id).canon.by_id(s.element_id).source.locator
                                                        if bundle(s.document_id).canon.by_id(s.element_id) else s.element_id),
               "explanation": s.explanation or s.quote} for s in (sources or [])]
        p = ctx.create_proposal({"document_id": document_id, "base_version": b.version, "operation": op,
                                 "target": target, "alternatives": [{"content": a} for a in alts],
                                 "rationale": rationale, "task_id": ctx.task_id, "evidence": ev})
        ctx.say("proposal_created", proposal_id=p["id"], operation=op, target=target, document_id=document_id,
                fact_preservation=p["validation"]["fact_preservation"], alternatives=len(p["alternatives"]))
        return {"proposal_id": p["id"], "document_id": document_id, "status": p["status"],
                "fact_preservation": p["validation"]["fact_preservation"], "issues": p["validation"]["issues"]}

    @tool
    def propose_replace_in_document(document_id: str, element_id: str, alternatives: list[str], rationale: str,
                                    sources: list[XEvidence] | None = None) -> str:
        """Propose alternative texts for a paragraph of ONE of the documents (e.g. to align a figure with the
        other document). Give the conflicting source elements in `sources`. A human reviews; nothing is applied."""
        return guarded(ctx, lambda: _proposal(document_id, "replace_paragraph", {"element_id": element_id},
                                              alternatives, rationale, sources))

    @tool
    def propose_cells_in_document(document_id: str, element_id: str, changes: list[CellChangeIn], rationale: str,
                                  sources: list[XEvidence] | None = None) -> str:
        """Propose cell corrections in a table/spreadsheet of ONE document (row 0 = header; use column names)."""
        def go():
            b = bundle(document_id)
            el = b.canon.by_id(element_id)
            rows = el.data.get("rows") if el is not None and el.type == "table" else None
            if not rows:
                raise ValueError(f"'{element_id}' is not a table in {document_id}")
            header = [h.strip().lower() for h in rows[0]]
            ch = []
            for c in changes:
                name = c.column.strip().lower()
                if name not in header:
                    raise ValueError(f"unknown column '{c.column}'. Columns: {', '.join(rows[0])}")
                ch.append({"row": c.row, "col": header.index(name), "value": c.value})
            return _proposal(document_id, "change_cells", {"element_id": element_id}, [{"changes": ch}],
                             rationale, sources)
        return guarded(ctx, go)

    return {t.name: t for t in (list_documents, read_element_x, read_section_x, search_document_collection,
                                compare_extracted_facts, verify_cross_document_references, report_cross_finding,
                                propose_replace_in_document, propose_cells_in_document)}


_ = BaseModel
