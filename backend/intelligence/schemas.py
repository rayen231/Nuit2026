"""Structured outputs exchanged between orchestrator and agents."""
from typing import Literal

from pydantic import BaseModel, Field

Strategy = Literal["direct", "single_agent", "sequential", "parallel", "hybrid"]


class AgentReport(BaseModel):
    """Final output of a specialist agent (findings/proposals are persisted by tools)."""

    summary: str = Field(description="Short summary for the user, in the document's language")
    open_questions: list[str] = Field(default_factory=list)


class PlanTask(BaseModel):
    agent: str
    goal: str
    document_ids: list[str] = Field(default_factory=list)


class Plan(BaseModel):
    strategy: Strategy
    complexity: Literal["simple", "medium", "complex"] = "medium"
    rationale: str = ""
    tasks: list[PlanTask] = Field(default_factory=list)


class ReviewItem(BaseModel):
    id: str = Field(description="Finding id (FND-...) or proposal id (PROP-...)")
    verdict: Literal["supported", "needs_attention", "unsupported"]
    reason: str = Field(description="One sentence, same language as the document")


class ReviewReport(BaseModel):
    verdicts: list[ReviewItem]
