"""Universal proposal contract (spec section 8): typed targets/contents per operation."""
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, Field, ValidationError


class Operation(StrEnum):
    replace_paragraph = "replace_paragraph"
    insert_section = "insert_section"
    delete_section = "delete_section"
    change_cells = "change_cells"
    delete_rows = "delete_rows"
    set_form_field = "set_form_field"
    set_metadata = "set_metadata"


DESTRUCTIVE = {Operation.delete_section, Operation.delete_rows}

PROPOSAL_STATUSES = (
    "draft", "pending_review", "approved", "rejected", "cancelled", "expired",
    "executing", "applied", "failed",
)


# ---- targets -------------------------------------------------------------------------------
class ElementTarget(BaseModel):
    element_id: str


class InsertTarget(BaseModel):
    # None = insert at the start. If it names a heading, the section goes after that whole section.
    after_element_id: str | None = None


class MetadataTarget(BaseModel):
    key: Literal["title", "language"]


class FieldTarget(BaseModel):
    element_id: str  # id of a form-field element (stage 7)


# ---- alternative contents ------------------------------------------------------------------
class TextContent(BaseModel):
    text: str = Field(min_length=0)


class SectionContent(BaseModel):
    heading: str = Field(min_length=1)
    level: int = Field(default=2, ge=1, le=6)
    paragraphs: list[str] = Field(default_factory=list)


class CellChange(BaseModel):
    row: int = Field(ge=0)
    col: int = Field(ge=0)
    value: str


class CellsContent(BaseModel):
    changes: list[CellChange] = Field(min_length=1)


class RowsContent(BaseModel):
    rows: list[int] = Field(min_length=1)  # row indexes (row 0 = header, cannot be deleted)


class NoContent(BaseModel):
    """delete_section carries no replacement content."""


REGISTRY: dict[Operation, tuple[type[BaseModel], type[BaseModel]]] = {
    Operation.replace_paragraph: (ElementTarget, TextContent),
    Operation.insert_section: (InsertTarget, SectionContent),
    Operation.delete_section: (ElementTarget, NoContent),
    Operation.change_cells: (ElementTarget, CellsContent),
    Operation.delete_rows: (ElementTarget, RowsContent),
    Operation.set_form_field: (FieldTarget, TextContent),
    Operation.set_metadata: (MetadataTarget, TextContent),
}


class ProposalInvalid(ValueError):
    """Schema-level problem with a proposal (never trust raw agent JSON)."""


def parse_target(op: Operation, raw: dict[str, Any]) -> BaseModel:
    try:
        return REGISTRY[op][0].model_validate(raw)
    except ValidationError as exc:
        raise ProposalInvalid(f"Invalid target for {op}: {exc.errors()[0]['msg']}") from exc


def parse_content(op: Operation, raw: Any) -> BaseModel:
    model = REGISTRY[op][1]
    try:
        if model is TextContent and isinstance(raw, str):
            return TextContent(text=raw)
        return model.model_validate(raw if raw is not None else {})
    except ValidationError as exc:
        err = exc.errors()[0]
        raise ProposalInvalid(f"Invalid content for {op}: {err['loc']} {err['msg']}") from exc


# ---- API-facing input ----------------------------------------------------------------------
class AlternativeIn(BaseModel):
    content: Any
    explanation: str = ""


class EvidenceItem(BaseModel):
    source_id: str
    location: str
    explanation: str = ""


class ProposalCreate(BaseModel):
    document_id: str
    base_version: int
    operation: Operation
    target: dict[str, Any]
    alternatives: list[AlternativeIn] = Field(min_length=1, max_length=5)
    recommended_index: int = 0
    rationale: str = ""
    evidence: list[EvidenceItem] = Field(default_factory=list)
    confidence: float | None = Field(default=None, ge=0, le=1)
    task_id: str | None = None
    source: Literal["agent", "manual"] = "agent"
