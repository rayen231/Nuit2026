"""Controlled patch executor: pure functions applying ONE approved operation to a canonical doc.

The only code path allowed to change document content. Raises PatchError (never partially applies).
"""
import copy
from typing import Any

from pydantic import BaseModel

from app.proposals.models import (
    CellsContent,
    ElementTarget,
    InsertTarget,
    MetadataTarget,
    Operation,
    RowsContent,
    SectionContent,
    TextContent,
    parse_content,
    parse_target,
)
from document_engine.canonical import (
    CanonicalDocument,
    Element,
    SourceRef,
    recompute_structure,
    section_span,
    table_preview,
)


class PatchError(ValueError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def _index(doc: CanonicalDocument, element_id: str) -> int:
    for i, e in enumerate(doc.elements):
        if e.id == element_id:
            return i
    raise PatchError("target_missing", f"Element {element_id} no longer exists")


def current_original(doc: CanonicalDocument, op: Operation, target: BaseModel, content: BaseModel) -> Any:
    """What the document holds right now at the target (server-side source of truth)."""
    if op in (Operation.replace_paragraph, Operation.delete_section):
        assert isinstance(target, ElementTarget)
        el = doc.elements[_index(doc, target.element_id)]
        allowed = ("heading", "paragraph", "list_item") if op == Operation.replace_paragraph else (
            "heading", "paragraph", "list_item", "table")
        if el.type not in allowed:  # images (and form fields) are read-only here
            raise PatchError("bad_target", f"Element {el.id} is a {el.type}: {op.value} is not allowed on it")
        return el.content
    if op == Operation.change_cells:
        assert isinstance(target, ElementTarget) and isinstance(content, CellsContent)
        el = doc.elements[_index(doc, target.element_id)]
        rows = el.data.get("rows")
        if el.type != "table" or rows is None:
            raise PatchError("bad_target", f"Element {el.id} is not a table")
        out = []
        for ch in content.changes:
            if ch.row >= len(rows) or ch.col >= len(rows[ch.row]):
                raise PatchError("bad_target", f"Cell ({ch.row},{ch.col}) is out of range")
            out.append({"row": ch.row, "col": ch.col, "value": rows[ch.row][ch.col]})
        return out
    if op == Operation.set_form_field:
        el = doc.elements[_index(doc, target.element_id)]
        if el.type != "field":
            raise PatchError("bad_target", f"Element {el.id} is not a form field")
        return el.content
    if op == Operation.delete_rows:
        assert isinstance(target, ElementTarget) and isinstance(content, RowsContent)
        el = doc.elements[_index(doc, target.element_id)]
        rows = el.data.get("rows")
        if el.type != "table" or rows is None:
            raise PatchError("bad_target", f"Element {el.id} is not a table")
        for r in content.rows:
            if r < 1 or r >= len(rows):
                raise PatchError("bad_target", f"Row {r} is out of range (row 0 is the header)")
        return [{"row": r, "values": rows[r]} for r in sorted(set(content.rows))]
    if op == Operation.set_metadata:
        assert isinstance(target, MetadataTarget)
        return getattr(doc.info, target.key)
    if op == Operation.insert_section:
        assert isinstance(target, InsertTarget)
        if target.after_element_id:
            _index(doc, target.after_element_id)
        return None
    raise PatchError("unsupported", f"Operation {op} is not supported on this document")


def apply_operation(
    doc: CanonicalDocument, operation: str, target_raw: dict, original: Any, content_raw: Any
) -> CanonicalDocument:
    """Return a NEW document with the operation applied. `original` must still match."""
    op = Operation(operation)
    target = parse_target(op, target_raw)
    content = parse_content(op, content_raw)
    now = current_original(doc, op, target, content)
    if now != original:
        raise PatchError("target_changed", "The target content changed since the proposal was made")
    new = copy.deepcopy(doc)

    if op == Operation.replace_paragraph:
        el = new.elements[_index(new, target.element_id)]
        if el.type not in ("heading", "paragraph", "list_item"):
            raise PatchError("bad_target", f"Cannot replace text of a {el.type}")
        assert isinstance(content, TextContent)
        el.content = content.text

    elif op == Operation.delete_section:
        i = _index(new, target.element_id)
        del new.elements[i:section_span(new.elements, i)]
        recompute_structure(new.elements)

    elif op == Operation.insert_section:
        assert isinstance(target, InsertTarget) and isinstance(content, SectionContent)
        if target.after_element_id is None:
            pos = 0
        else:
            i = _index(new, target.after_element_id)
            pos = section_span(new.elements, i)
        nid = int(new.next_element_id()[1:])
        fresh: list[Element] = []

        def mk(type_: str, text: str, level: int | None = None) -> None:
            nonlocal nid
            fresh.append(Element(
                id=f"e{nid:04d}", type=type_, content=text, level=level,
                source=SourceRef(order=0, locator="Inserted by approved proposal"),
            ))
            nid += 1

        mk("heading", content.heading, content.level)
        for p in content.paragraphs:
            mk("paragraph", p)
        new.elements[pos:pos] = fresh
        recompute_structure(new.elements)

    elif op == Operation.change_cells:
        assert isinstance(content, CellsContent)
        el = new.elements[_index(new, target.element_id)]
        rows = el.data["rows"]
        for ch in content.changes:
            rows[ch.row][ch.col] = ch.value
        el.content = table_preview(rows)

    elif op == Operation.set_form_field:
        assert isinstance(content, TextContent)
        el = new.elements[_index(new, target.element_id)]
        el.content = content.text
        el.data["value"] = content.text

    elif op == Operation.delete_rows:
        assert isinstance(content, RowsContent)
        el = new.elements[_index(new, target.element_id)]
        drop = set(content.rows)
        el.data["rows"] = [r for i, r in enumerate(el.data["rows"]) if i not in drop]
        el.data["n_rows"] = len(el.data["rows"]) - 1
        el.content = table_preview(el.data["rows"])

    elif op == Operation.set_metadata:
        assert isinstance(content, TextContent)
        setattr(new.info, target.key, content.text)

    else:
        raise PatchError("unsupported", f"Operation {op} is not supported yet")
    return new
