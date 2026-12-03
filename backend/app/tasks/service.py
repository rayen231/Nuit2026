"""Task lifecycle: created -> queued -> running -> completed | failed | cancelled.

One running chat task per session (turn lease). Tasks run as asyncio tasks in-process; events are
persisted so a refreshed UI can recover. Orchestration is injected (`orchestrator_factory`) so tests
can run it with scripted models.
"""
import asyncio
import hashlib
import json
import uuid
from collections.abc import Callable
from datetime import UTC, datetime

from app import db
from app.config import get_settings
from app.documents import service as docs
from app.facts import service as facts_service
from app.findings import service as findings
from app.findings.service import FindingIn
from app.llm.router import get_model_chain
from app.proposals import service as proposals
from app.proposals.models import ProposalCreate
from app.tasks.events import TaskStream
from app.vision import ask_about_image
from intelligence.orchestrator import Deps, DocBundle, Orchestrator

DEFAULT_USER = docs.DEFAULT_USER
ACTIVE = ("created", "queued", "running")
RUNNING: dict[str, asyncio.Task] = {}
CANCEL_FLAGS: set[str] = set()


class TaskError(Exception):
    def __init__(self, status: int, code: str, message: str):
        super().__init__(message)
        self.status, self.code, self.message = status, code, message


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _task_row(r) -> dict:
    d = dict(r)
    for k in ("document_ids", "plan", "output", "attachments"):
        d[k] = json.loads(d[k]) if d[k] else None
    return d


def get_task(tid: str) -> dict:
    with db.read() as conn:
        r = conn.execute("SELECT * FROM tasks WHERE id=?", (tid,)).fetchone()
    if not r:
        raise TaskError(404, "not_found", "Task not found")
    return _task_row(r)


def list_children(tid: str) -> list[dict]:
    get_task(tid)
    with db.read() as conn:
        rows = conn.execute("SELECT * FROM tasks WHERE parent_task_id=? ORDER BY created_at",
                            (tid,)).fetchall()
    return [_task_row(r) for r in rows]


def list_session_tasks(session_id: str, limit: int = 20) -> list[dict]:
    with db.read() as conn:
        rows = conn.execute("SELECT * FROM tasks WHERE session_id=? AND kind='chat' ORDER BY created_at DESC"
                            " LIMIT ?", (session_id, limit)).fetchall()
    return [_task_row(r) for r in rows]


def chat_history(session_id: str, limit: int = 40) -> list[dict]:
    with db.read() as conn:
        rows = conn.execute("SELECT role, content, task_id, created_at FROM chat_messages"
                            " WHERE session_id=? ORDER BY id DESC LIMIT ?", (session_id, limit)).fetchall()
    return [dict(r) for r in reversed(rows)]


def _set_status(tid: str, status: str, **cols) -> None:
    sets, args = ["status=?"], [status]
    for k, v in cols.items():
        sets.append(f"{k}=?")
        args.append(json.dumps(v, ensure_ascii=False, default=str) if isinstance(v, dict | list) else v)
    with db.write() as conn:
        conn.execute(f"UPDATE tasks SET {', '.join(sets)} WHERE id=?", [*args, tid])


def recover_after_restart() -> int:
    """Tasks left running by a previous process cannot continue: mark them failed."""
    with db.write() as conn:
        cur = conn.execute("UPDATE tasks SET status='failed', error='interrupted by server restart',"
                           " completed_at=? WHERE status IN ('created','queued','running')", (_now(),))
        return cur.rowcount


# ------------------------------------------------------------------ create
def create_chat_task(document_id: str, message: str, idempotency_key: str | None = None,
                     start: bool = True, orchestrator_factory: Callable | None = None,
                     attachment_ids: list[str] | None = None, document_ids: list[str] | None = None) -> dict:
    docs.get_document(document_id)  # 404 if missing
    all_docs = [document_id, *[d for d in (document_ids or []) if d != document_id]][:5]
    for extra in all_docs[1:]:
        docs.get_document(extra)
    message = message.strip()
    if not message:
        raise TaskError(422, "empty_message", "Message is empty")
    scope = f"task:{document_id}"
    fp = hashlib.sha256(message.encode()).hexdigest()
    tid = f"TASK-{uuid.uuid4().hex[:10].upper()}"
    with db.write() as conn:
        if idempotency_key:
            hit = conn.execute("SELECT fingerprint, response FROM idempotency WHERE scope=? AND key=?",
                               (scope, idempotency_key)).fetchone()
            if hit:
                if hit["fingerprint"] != fp:
                    raise TaskError(409, "idempotency_mismatch", "Key reused with a different message")
                return get_task(json.loads(hit["response"])["id"])
        busy = conn.execute("SELECT id FROM tasks WHERE session_id=? AND kind='chat' AND status IN"
                            " ('created','queued','running')", (document_id,)).fetchone()
        if busy:
            raise TaskError(409, "session_busy", f"Task {busy['id']} is still running for this document")
        now = _now()
        for aid in attachment_ids or []:
            if not conn.execute("SELECT 1 FROM attachments WHERE id=? AND session_id=?", (aid, document_id)).fetchone():
                raise TaskError(422, "bad_attachment", f"Unknown attachment {aid}")
        conn.execute("INSERT INTO tasks (id, kind, session_id, document_ids, input, status, created_at, attachments)"
                     " VALUES (?,?,?,?,?,'queued',?,?)",
                     (tid, "chat", document_id, json.dumps(all_docs), message, now,
                      json.dumps(attachment_ids or [])))
        conn.execute("INSERT INTO chat_messages (session_id, role, content, task_id, created_at)"
                     " VALUES (?,?,?,?,?)", (document_id, "user", message, tid, now))
        if idempotency_key:
            conn.execute("INSERT INTO idempotency (scope, key, fingerprint, response, created_at)"
                         " VALUES (?,?,?,?,?)", (scope, idempotency_key, fp, json.dumps({"id": tid}), now))
        db.audit(conn, "user", DEFAULT_USER, "task_created", "task", tid, document_id, {"message": message[:200]})
    if start:
        RUNNING[tid] = asyncio.get_running_loop().create_task(
            run_chat_task(tid, orchestrator_factory or default_orchestrator_factory))
    return get_task(tid)


# ------------------------------------------------------------------ run
def default_orchestrator_factory(deps: Deps) -> Orchestrator:
    return Orchestrator(deps)


def build_deps(tid: str, stream: TaskStream) -> Deps:
    canon_cache: dict[str, object] = {}

    def load_doc(doc_id: str) -> DocBundle:
        version, canon = docs.load_version(doc_id)
        canon_cache[doc_id] = canon
        return DocBundle(doc_id, version, canon, docs.get_document(doc_id))

    def create_proposal(payload: dict) -> dict:
        return proposals.create_proposal(ProposalCreate(**payload), actor=payload.get("task_id"))

    def create_finding(doc_id: str, payload: dict, task_id: str | None, agent: str) -> dict:
        canon = canon_cache.get(doc_id) or docs.load_version(doc_id)[1]
        return findings.create_finding(doc_id, canon, FindingIn(**payload), task_id, agent,  # type: ignore[arg-type]
                                       canons=canon_cache)

    def start_child(agent: str, goal: str, doc_id: str) -> str:
        cid = f"TASK-{uuid.uuid4().hex[:10].upper()}"
        with db.write() as conn:
            conn.execute("INSERT INTO tasks (id, kind, parent_task_id, session_id, document_ids, agent,"
                         " input, status, created_at, started_at) VALUES (?,?,?,?,?,?,?,'running',?,?)",
                         (cid, "agent", tid, doc_id, json.dumps([doc_id]), agent, goal, _now(), _now()))
        return cid

    def finish_child(cid: str, run, summary: str) -> None:
        if not cid:
            return
        status = "completed" if run.exit_reason == "completed" else "failed"
        _set_status(cid, status, output={"summary": summary}, exit_reason=run.exit_reason,
                    error=run.error, tokens=run.tokens, completed_at=_now())

    def collect_artifacts(root: str) -> dict:
        with db.read() as conn:
            ids = [root] + [r["id"] for r in conn.execute("SELECT id FROM tasks WHERE parent_task_id=?", (root,))]
            marks = ",".join("?" * len(ids))
            f = [dict(r) for r in conn.execute(
                f"SELECT id, finding_type, severity, description, evidence FROM findings WHERE task_id IN ({marks})", ids)]
            p = [dict(r) for r in conn.execute(
                f"SELECT id, operation, target, original, rationale, validation, recommended_alternative FROM proposals WHERE task_id IN ({marks})", ids)]
        for x in f:
            x["evidence"] = json.loads(x["evidence"])
        for x in p:
            x["target"], x["original"] = json.loads(x["target"]), json.loads(x["original"] or "null")
            x["deterministic_check"] = json.loads(x.pop("validation"))
            with db.read() as conn:
                alt = conn.execute("SELECT content FROM proposal_alternatives WHERE proposal_id=? AND id=?",
                                   (x["id"], x.pop("recommended_alternative"))).fetchone()
            x["recommended"] = json.loads(alt["content"]) if alt else None
        return {"findings": f, "proposals": p}

    def save_review(kind: str, item_id: str, review: dict) -> None:
        (findings.save_review if kind == "finding" else proposals.save_review)(item_id, review)

    def get_asset(doc_id: str, element_id: str) -> tuple[bytes, str] | None:
        _, canon = docs.load_version(doc_id)
        el = canon.by_id(element_id)
        key = el.data.get("asset") if el is not None and el.type == "image" else None
        path = get_settings().data_dir / key if key else None
        return (path.read_bytes(), el.data.get("mime") or "image/png") if path and path.is_file() else None

    def load_attachments() -> list[dict]:
        with db.read() as conn:
            row = conn.execute("SELECT attachments, session_id FROM tasks WHERE id=?", (tid,)).fetchone()
            ids = json.loads(row["attachments"]) if row and row["attachments"] else []
            rows = [conn.execute("SELECT * FROM attachments WHERE id=?", (a,)).fetchone() for a in ids]
        return [{"id": r["id"], "filename": r["filename"], "mime": r["mime"],
                 "bytes": (get_settings().data_dir / r["storage_key"]).read_bytes()} for r in rows if r]

    return Deps(load_doc=load_doc, get_asset=get_asset, vision_ask=ask_about_image,
                attachments=load_attachments(),
                facts_for=lambda b: facts_service.get_facts(b.doc_id, b.version, b.canon), create_proposal=create_proposal, create_finding=create_finding,
                chain_factory=get_model_chain, emit=stream,
                is_cancelled=lambda: tid in CANCEL_FLAGS, start_child=start_child,
                finish_child=finish_child, collect_artifacts=collect_artifacts,
                save_review=save_review, root_task_id=tid)


def _artifacts(tid: str) -> dict:
    with db.read() as conn:
        ids = [tid] + [r["id"] for r in conn.execute("SELECT id FROM tasks WHERE parent_task_id=?", (tid,))]
        marks = ",".join("?" * len(ids))
        props = [r["id"] for r in conn.execute(f"SELECT id FROM proposals WHERE task_id IN ({marks})", ids)]
        finds = [r["id"] for r in conn.execute(f"SELECT id FROM findings WHERE task_id IN ({marks})", ids)]
    return {"proposal_ids": props, "finding_ids": finds}


async def run_chat_task(tid: str, orchestrator_factory: Callable) -> None:
    task = get_task(tid)
    stream = TaskStream(tid)
    _set_status(tid, "running", started_at=_now())
    stream("task_started", {"message": task["input"]})
    try:
        history = [m for m in chat_history(task["session_id"]) if m["task_id"] != tid]
        orch = orchestrator_factory(build_deps(tid, stream))
        result = await orch.run(task["input"], task["document_ids"], history)
        art = _artifacts(tid)
        out = {**result, **art}
        with db.write() as conn:
            conn.execute("INSERT INTO chat_messages (session_id, role, content, task_id, created_at)"
                         " VALUES (?,?,?,?,?)", (task["session_id"], "assistant", result["answer"], tid, _now()))
        if tid in CANCEL_FLAGS:
            raise asyncio.CancelledError
        _set_status(tid, "completed", output=out, plan=result["plan"], completed_at=_now())
        stream("task_completed", {"answer": result["answer"], **art})
    except asyncio.CancelledError:
        _set_status(tid, "cancelled", completed_at=_now(), error="cancelled by user")
        stream("task_cancelled", {})
    except Exception as exc:  # noqa: BLE001 - recorded as a failed task
        _set_status(tid, "failed", error=str(exc)[:500], completed_at=_now())
        stream("task_failed", {"error": str(exc)[:500]})
    finally:
        stream.close()
        RUNNING.pop(tid, None)
        CANCEL_FLAGS.discard(tid)


def cancel_task(tid: str) -> dict:
    task = get_task(tid)
    if task["status"] not in ACTIVE:
        raise TaskError(409, "not_running", f"Task is {task['status']}")
    CANCEL_FLAGS.add(tid)
    running = RUNNING.get(tid)
    if running:
        running.cancel()
    else:  # not owned by this process
        _set_status(tid, "cancelled", completed_at=_now(), error="cancelled by user")
    return get_task(tid)
