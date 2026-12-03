"""Canonical document model: the single representation every extractor produces.

Element IDs are sequential (`e0001`...), unique within a document, stable across versions
(untouched elements keep their ID) and never reused (inserted elements get max+1).
Proposals target these IDs.
"""
from typing import Any, Literal

from pydantic import BaseModel, Field, PrivateAttr

ElementType = Literal["heading", "paragraph", "list_item", "table", "image", "field"]


class SourceRef(BaseModel):
    page: int | None = None  # 1-based, when the format has pages
    order: int  # reading order within the document
    locator: str  # human-readable, e.g. "Page 2, paragraph 3"


class Element(BaseModel):
    id: str
    type: ElementType
    content: str = ""  # text; for tables a flattened text rendering
    level: int | None = None  # heading level 1..6
    parent_id: str | None = None  # id of the enclosing section heading
    source: SourceRef
    data: dict[str, Any] = Field(default_factory=dict)  # e.g. {"rows": [[...]]} for tables
    metadata: dict[str, Any] = Field(default_factory=dict)


class DocumentInfo(BaseModel):
    title: str | None = None
    language: str | None = None
    page_count: int | None = None
    source_format: str
    families: list[str]
    flags: list[str] = Field(default_factory=list)  # e.g. "scanned", "has_form_fields"


class CanonicalDocument(BaseModel):
    info: DocumentInfo
    elements: list[Element]
    # binary assets (images) discovered during extraction: element id -> bytes (not serialised)
    _assets: dict[str, bytes] = PrivateAttr(default_factory=dict)
    _asset_mimes: dict[str, str] = PrivateAttr(default_factory=dict)

    def by_id(self, element_id: str) -> Element | None:
        return next((e for e in self.elements if e.id == element_id), None)

    def outline(self) -> list[Element]:
        return [e for e in self.elements if e.type == "heading"]

    def next_element_id(self) -> str:
        nums = [int(e.id[1:]) for e in self.elements if e.id[1:].isdigit()]
        return f"e{(max(nums) if nums else 0) + 1:04d}"


class ElementBuilder:
    """Assigns IDs, reading order and section parents while an extractor walks a document."""

    def __init__(self) -> None:
        self.elements: list[Element] = []
        self._section_stack: list[Element] = []  # open headings, by level

    def add(
        self,
        type: ElementType,
        content: str,
        *,
        level: int | None = None,
        page: int | None = None,
        locator: str | None = None,
        data: dict[str, Any] | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> Element:
        order = len(self.elements)
        if type == "heading":
            lvl = level or 1
            while self._section_stack and (self._section_stack[-1].level or 1) >= lvl:
                self._section_stack.pop()
        parent = self._section_stack[-1].id if self._section_stack else None
        el = Element(
            id=f"e{order + 1:04d}",
            type=type,
            content=content,
            level=level,
            parent_id=parent,
            source=SourceRef(page=page, order=order, locator=locator or f"Element {order + 1}"),
            data=data or {},
            metadata=metadata or {},
        )
        self.elements.append(el)
        if type == "heading":
            self._section_stack.append(el)
        return el


def recompute_structure(elements: list[Element]) -> None:
    """Re-derive reading order and section parents after elements were inserted or removed.

    IDs are left untouched (stable); only `source.order` and `parent_id` are recomputed.
    """
    stack: list[Element] = []
    for order, el in enumerate(elements):
        if el.type == "heading":
            lvl = el.level or 1
            while stack and (stack[-1].level or 1) >= lvl:
                stack.pop()
        el.parent_id = stack[-1].id if stack else None
        el.source.order = order
        if el.type == "heading":
            stack.append(el)


def section_span(elements: list[Element], index: int) -> int:
    """Index one past the end of the section starting at `index` (heading + its subtree).

    For a non-heading element the span is just that element.
    """
    head = elements[index]
    if head.type != "heading":
        return index + 1
    lvl = head.level or 1
    j = index + 1
    while j < len(elements) and not (elements[j].type == "heading" and (elements[j].level or 1) <= lvl):
        j += 1
    return j


def table_preview(rows: list[list[str]], max_rows: int = 12) -> str:
    """Flat text for a table element; big datasets are summarised (full data lives in data.rows)."""
    shown = rows[:max_rows]
    text = "\n".join(" | ".join(r) for r in shown)
    if len(rows) > max_rows:
        text += f"\n... ({len(rows)} rows in total, {len(rows) - max_rows} not shown)"
    return text


def element_text(el: Element) -> str:
    """Full searchable text of an element (tables: every cell; form fields: label + name + value)."""
    if el.type == "table" and el.data.get("rows"):
        return "\n".join(" | ".join(r) for r in el.data["rows"])
    if el.type == "field":
        d = el.data
        return f"{d.get('label') or d.get('name')} ({d.get('name')}): {el.content}"
    return el.content
