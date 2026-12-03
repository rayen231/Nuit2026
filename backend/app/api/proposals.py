from typing import Annotated

from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel

from app.documents import service as docs
from app.proposals import regenerate as regen
from app.proposals import service
from app.proposals.models import ProposalCreate
from app.proposals.service import ProposalError

router = APIRouter(tags=["proposals"])


def _err(exc: ProposalError) -> HTTPException:
    return HTTPException(exc.status, {"code": exc.code, "message": exc.message})


class ApproveIn(BaseModel):
    alternative_id: str
    confirm: bool = False


class RejectIn(BaseModel):
    reason: str = ""


class ApplyIn(BaseModel):
    rebase: bool = False


class BatchApplyIn(BaseModel):
    proposal_ids: list[str]
    rebase: bool = False


@router.post("/proposals", status_code=201)
def create(body: ProposalCreate) -> dict:
    try:
        return service.create_proposal(body, actor="manual-api")
    except docs.NotFound as exc:
        raise HTTPException(404, "Document or version not found") from exc
    except ProposalError as exc:
        raise _err(exc) from exc


@router.get("/documents/{doc_id}/proposals")
def list_for_document(doc_id: str, status: str | None = None) -> list[dict]:
    try:
        return service.list_proposals(doc_id, status)
    except docs.NotFound as exc:
        raise HTTPException(404, "Document not found") from exc


@router.get("/proposals/{pid}")
def get(pid: str) -> dict:
    try:
        return service.get_proposal(pid)
    except ProposalError as exc:
        raise _err(exc) from exc


@router.get("/proposals/{pid}/alternatives")
def alternatives(pid: str) -> list[dict]:
    return get(pid)["alternatives"]


@router.post("/proposals/{pid}/approve")
def approve(pid: str, body: ApproveIn) -> dict:
    try:
        return service.approve(pid, body.alternative_id, body.confirm)
    except ProposalError as exc:
        raise _err(exc) from exc


@router.post("/proposals/{pid}/reject")
def reject(pid: str, body: RejectIn) -> dict:
    try:
        return service.reject(pid, body.reason)
    except ProposalError as exc:
        raise _err(exc) from exc


@router.post("/proposals/{pid}/apply")
def apply_one(
    pid: str, body: ApplyIn, idempotency_key: Annotated[str | None, Header()] = None
) -> dict:
    try:
        return service.apply([pid], body.rebase, idempotency_key=idempotency_key)
    except ProposalError as exc:
        raise _err(exc) from exc


@router.post("/documents/{doc_id}/proposals/apply")
def apply_batch(
    doc_id: str, body: BatchApplyIn, idempotency_key: Annotated[str | None, Header()] = None
) -> dict:
    try:
        docs.get_document(doc_id)
        return service.apply(body.proposal_ids, body.rebase, idempotency_key=idempotency_key)
    except docs.NotFound as exc:
        raise HTTPException(404, "Document not found") from exc
    except ProposalError as exc:
        raise _err(exc) from exc


@router.get("/documents/{doc_id}/audit")
def audit(doc_id: str) -> list[dict]:
    try:
        return service.list_audit(doc_id)
    except docs.NotFound as exc:
        raise HTTPException(404, "Document not found") from exc


class RegenerateIn(BaseModel):
    instruction: str = ""


@router.post("/proposals/{pid}/regenerate")
async def regenerate(pid: str, body: RegenerateIn) -> dict:
    try:
        return await regen.regenerate(pid, body.instruction)
    except ProposalError as exc:
        raise _err(exc) from exc


class ManualIn(BaseModel):
    content: dict | str  # text for text operations; JSON content otherwise


@router.post("/proposals/{pid}/manual-edit", status_code=201)
def manual_edit(pid: str, body: ManualIn) -> dict:
    try:
        return service.manual_edit(pid, body.content)
    except ProposalError as exc:
        raise _err(exc) from exc
