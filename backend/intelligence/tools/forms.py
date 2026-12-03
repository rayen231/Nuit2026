"""Form tools: deterministic validation + propose-only field changes (never invent data)."""
import json
from typing import Any

from langchain_core.tools import BaseTool, tool
from pydantic import BaseModel, Field

from document_engine.canonical import element_text
from document_engine.forms import validate_form
from intelligence.tools.documents import ToolContext, guarded


class FieldChange(BaseModel):
    field: str = Field(description="Field name (or element id)")
    value: str = Field(description="Proposed new value")
    rationale: str = ""
    derived_from: list[str] = Field(
        default_factory=list,
        description="Names of OTHER fields whose values justify this value. REQUIRED when the field is empty.")


def _js(v: Any) -> str:
    return json.dumps(v, ensure_ascii=False, default=str)


def build_form_tools(ctx: ToolContext) -> dict[str, BaseTool]:
    canon = ctx.canon

    def fields() -> list[tuple[Any, dict]]:
        out = []
        for e in canon.elements:
            if e.type == "field":
                out.append((e, {**e.data, "value": e.content}))
        return out

    def find(ref: str):
        for e, f in fields():
            if ref in (e.id, f["name"]) or ref.lower() == str(f.get("label", "")).lower():
                return e, f
        raise ValueError(f"Unknown field '{ref}'. Fields: {', '.join(f['name'] for _, f in fields())}")

    @tool
    def inspect_form() -> str:
        """List every form field: element id, name, label, type, required, current value, constraints."""
        rows = [{"element_id": e.id, "name": f["name"], "label": f["label"], "type": f["field_type"],
                 "required": f["required"], "required_if": f.get("required_if"), "options": f.get("options"),
                 "constraints": f.get("constraints"), "value": f["value"], "page": e.source.page}
                for e, f in fields()]
        return _js({"field_count": len(rows), "fields": rows})

    @tool
    def validate_form_fields() -> str:
        """Deterministic validation of the whole form: missing required (incl. conditional), invalid
        types/formats, constraint violations, invalid choices, cross-field inconsistencies.
        Each issue has `evidence_quote` you can copy verbatim into report_finding."""
        fs = fields()
        by_name = {f["name"]: (e, f) for e, f in fs}
        issues = []
        for i in validate_form([f for _, f in fs]):
            e, f = by_name[i.field]
            issues.append({"element_id": e.id, "field": i.field, "kind": i.kind, "message": i.message,
                           "evidence_quote": element_text(e), "current_value": f["value"]})
        return _js({"issue_count": len(issues), "issues": issues,
                    "note": "Never invent values for empty fields: report them as findings."})

    @tool
    def propose_field_changes(changes: list[FieldChange], rationale: str) -> str:
        """Propose corrections to field values (one proposal per field). Allowed: fixing a malformed
        value (format, typo, normalisation) or filling a field from OTHER fields' data (derived_from).
        FORBIDDEN: inventing personal or factual information for an empty field."""
        def go() -> dict:
            made = []
            for ch in changes:
                e, f = find(ch.field)
                if not f["value"].strip():
                    srcs = [find(n) for n in ch.derived_from]
                    if not srcs or not all(sf["value"].strip() for _, sf in srcs):
                        raise ValueError(
                            f"Refused for '{f['name']}': the field is empty and no non-empty source field was "
                            "given in derived_from. Never invent data; report the gap as a finding instead.")
                    evidence = [{"source_id": ctx.doc_id, "location": se.source.locator, "explanation": element_text(se)}
                                for se, _ in srcs]
                else:
                    evidence = [{"source_id": ctx.doc_id, "location": e.source.locator, "explanation": element_text(e)}]
                p = ctx.create_proposal({
                    "document_id": ctx.doc_id, "base_version": ctx.version, "operation": "set_form_field",
                    "target": {"element_id": e.id}, "alternatives": [{"content": ch.value}],
                    "rationale": ch.rationale or rationale, "task_id": ctx.task_id, "evidence": evidence})
                ctx.say("proposal_created", proposal_id=p["id"], operation="set_form_field",
                        target={"element_id": e.id}, fact_preservation="not_applicable", alternatives=1)
                made.append({"field": f["name"], "proposal_id": p["id"],
                             "constraint_issues": p["alternatives"][0]["validation"]["issues"]})
            return {"proposals": made}
        return guarded(ctx, go)

    return {t.name: t for t in (inspect_form, validate_form_fields, propose_field_changes)}
