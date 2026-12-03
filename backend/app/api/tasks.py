import asyncio
import json
from typing import Annotated

from fastapi import APIRouter, Header, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from app.documents import service as docs
from app.findings import service as findings
from app.quality import service as quality
from app.tasks import events, service

router = APIRouter(tags=["tasks"])


def _err(exc: service.TaskError) -> HTTPException:
    return HTTPException(exc.status, {"code": exc.code, "message": exc.message})


class TaskIn(BaseModel):
    document_id: str
    message: str
    attachment_ids: list[str] = []
    document_ids: list[str] = []  # extra documents for cross-document tasks


@router.post("/tasks", status_code=202)
async def create_task(body: TaskIn, idempotency_key: Annotated[str | None, Header()] = None) -> dict:
    try:
        return service.create_chat_task(body.document_id, body.message, idempotency_key,
                                        attachment_ids=body.attachment_ids, document_ids=body.document_ids)
    except docs.NotFound as exc:
        raise HTTPException(404, "Document not found") from exc
    except service.TaskError as exc:
        raise _err(exc) from exc


@router.get("/tasks/{tid}")
def get_task(tid: str) -> dict:
    try:
        return service.get_task(tid)
    except service.TaskError as exc:
        raise _err(exc) from exc


@router.get("/tasks/{tid}/agents")
def agents(tid: str) -> list[dict]:
    try:
        return service.list_children(tid)
    except service.TaskError as exc:
        raise _err(exc) from exc


@router.post("/tasks/{tid}/cancel")
def cancel(tid: str) -> dict:
    try:
        return service.cancel_task(tid)
    except service.TaskError as exc:
        raise _err(exc) from exc


@router.get("/tasks/{tid}/events")
async def stream_events(
    tid: str, request: Request, last_seq: int | None = None,
    last_event_id: Annotated[str | None, Header()] = None,
) -> StreamingResponse:
    try:
        service.get_task(tid)
    except service.TaskError as exc:
        raise _err(exc) from exc
    after = last_seq if last_seq is not None else int(last_event_id or 0)

    def frame(ev: dict) -> str:
        head = f"id: {ev['seq']}\n" if ev.get("seq") else ""
        return f"{head}event: {ev['event']}\ndata: {json.dumps(ev, ensure_ascii=False)}\n\n"

    async def gen():
        q = events.HUB.subscribe(tid)  # subscribe BEFORE replay so nothing is missed
        try:
            yield ": open\n\n"
            sent = after
            for ev in events.replay(tid, after):
                sent = ev["seq"]
                yield frame(ev)
                if ev["event"] in events.TERMINAL:
                    return
            if service.get_task(tid)["status"] not in service.ACTIVE:
                return
            while not await request.is_disconnected():
                try:
                    ev = await asyncio.wait_for(q.get(), timeout=15)
                except TimeoutError:
                    yield ": keepalive\n\n"
                    continue
                if ev.get("event") == "_overflow":
                    yield "event: replay_truncated\ndata: {}\n\n"
                    return
                if ev.get("seq") and ev["seq"] <= sent:
                    continue
                if ev.get("seq"):
                    sent = ev["seq"]
                yield frame(ev)
                if ev["event"] in events.TERMINAL:
                    return
        finally:
            events.HUB.unsubscribe(tid, q)

    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@router.get("/documents/{doc_id}/tasks")
def document_tasks(doc_id: str) -> list[dict]:
    try:
        docs.get_document(doc_id)
    except docs.NotFound as exc:
        raise HTTPException(404, "Document not found") from exc
    return service.list_session_tasks(doc_id)


@router.get("/documents/{doc_id}/chat")
def chat(doc_id: str) -> list[dict]:
    try:
        docs.get_document(doc_id)
    except docs.NotFound as exc:
        raise HTTPException(404, "Document not found") from exc
    return service.chat_history(doc_id)


@router.get("/documents/{doc_id}/findings")
def list_findings(doc_id: str, status: str | None = None) -> list[dict]:
    try:
        docs.get_document(doc_id)
    except docs.NotFound as exc:
        raise HTTPException(404, "Document not found") from exc
    return findings.list_findings(doc_id, status)


@router.get("/findings/{fid}")
def get_finding(fid: str) -> dict:
    try:
        return findings.get_finding(fid)
    except LookupError as exc:
        raise HTTPException(404, "Finding not found") from exc


class StatusIn(BaseModel):
    status: str


@router.patch("/findings/{fid}/status")
def set_finding_status(fid: str, body: StatusIn) -> dict:
    if body.status not in ("open", "acknowledged", "dismissed", "resolved"):
        raise HTTPException(422, "Invalid status")
    try:
        return findings.set_status(fid, body.status)  # type: ignore[arg-type]
    except LookupError as exc:
        raise HTTPException(404, "Finding not found") from exc


@router.get("/documents/{doc_id}/quality")
def quality_report(doc_id: str) -> dict:
    try:
        return quality.quality_report(doc_id)
    except docs.NotFound as exc:
        raise HTTPException(404, "Document not found") from exc


@router.get("/documents/{doc_id}/facts")
def document_facts(doc_id: str, version: int | None = None) -> list[dict]:
    """Deterministically extracted facts (amounts, counts, dates) with source elements."""
    from app.facts import service as facts_service
    try:
        number, canon = docs.load_version(doc_id, version)
    except docs.NotFound as exc:
        raise HTTPException(404, "Document or version not found") from exc
    facts_service.get_facts(doc_id, number, canon)
    return facts_service.list_facts(doc_id, number)
