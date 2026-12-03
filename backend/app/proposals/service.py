"""Proposal lifecycle: create -> pending_review -> approved -> applied (or rejected/failed).

Nothing here is reachable by agents except `create_proposal`. Applying requires a human approval
record, a matching base version, an unconsumed approval token, and a passing executor run.
"""
import hashlib
import json
import uuid
from datetime import UTC, datetime
from typing import Any

from app import db
from app.config import get_settings
from app.documents import service as docs
from app.proposals import executor
from app.proposals.executor import PatchError
from app.proposals.models import (
    DESTRUCTIVE,
    Operation,
    ProposalCreate,
    ProposalInvalid,
    parse_content,
    parse_target,
)
from app.proposals.validators import fact_preservation
from document_engine.canonical import CanonicalDocument
from document_engine.forms import validate_value

DEFAULT_USER = docs.DEFAULT_USER


class ProposalError(Exception):
    def __init__(self, status: int, code: str, message: str):
        super().__init__(message)
        self.status, self.code, self.message = status, code, message


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _j(v: Any) -> str:
    return json.dumps(v, ensure_ascii=False)


# ------------------------------------------------------------------ create
def create_proposal(pc: ProposalCreate, actor: str | None = None) -> dict:
    """Validate and store a proposal. `original` is ALWAYS read from the document server-side."""
    _, canon = docs.load_version(pc.document_id, pc.base_version)  # NotFound if missing
    op = pc.operation
    try:
        target = parse_target(op, pc.target)
        alts = []
        for i, a in enumerate(pc.alternatives, 1):
            content = parse_content(op, a.content)
            original = executor.current_original(canon, op, target, content)
            status, issues = "not_applicable", []
            if op == Operation.replace_paragraph:
                status, issues = fact_preservation(str(original), content.text)  # type: ignore[attr-defined]
            elif op == Operation.set_form_field:
                el = canon.by_id(target.element_id)  # type: ignore[attr-defined]
                if not str(original).strip() and pc.source == "agent" and not pc.evidence:
                    raise ProposalError(422, "no_invention", "Refusé : remplir un champ vide exige une source "
                                        "(evidence). Ne jamais inventer d'information personnelle ou factuelle.")
                issues = [i.message for i in validate_value(el.data, content.text)]  # type: ignore[attr-defined]
            alts.append({
                "id": f"ALT-{i:03d}", "content": content.model_dump(), "original": original,
                "explanation": a.explanation,
                "validation": {"schema_valid": True, "fact_preservation": status, "issues": issues},
            })
    except (ProposalInvalid, PatchError) as exc:
        raise ProposalError(422, getattr(exc, "code", "invalid_proposal"), str(exc)) from exc
    if not 0 <= pc.recommended_index < len(alts):
        raise ProposalError(422, "invalid_proposal", "recommended_index out of range")
    rec = alts[pc.recommended_index]
    existing = _pending_duplicate(pc, target)
    if existing:
        return {**get_proposal(existing), "deduplicated": True}
    pid = f"PROP-{uuid.uuid4().hex[:8].upper()}"
    now = _now()
    validation = {
        "schema_valid": True,
        "fact_preservation": rec["validation"]["fact_preservation"],
        "issues": rec["validation"]["issues"],
        "confidence": pc.confidence,
    }
    with db.write() as conn:
        conn.execute(
            "INSERT INTO proposals (id, document_id, base_version, task_id, operation, target,"
            " original, rationale, evidence, validation, status, source, recommended_alternative,"
            " created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,'pending_review',?,?,?,?)",
            (pid, pc.document_id, pc.base_version, pc.task_id, op.value, _j(target.model_dump()),
             _j(rec["original"]), pc.rationale, _j([e.model_dump() for e in pc.evidence]),
             _j(validation), pc.source, rec["id"], now, now),
        )
        for a in alts:
            conn.execute(
                "INSERT INTO proposal_alternatives (proposal_id, id, content, original,"
                " explanation, validation) VALUES (?,?,?,?,?,?)",
                (pid, a["id"], _j(a["content"]), _j(a["original"]), a["explanation"],
                 _j(a["validation"])),
            )
        db.audit(conn, "agent" if pc.source == "agent" else "user", actor or DEFAULT_USER,
                 "proposal_created", "proposal", pid, pc.document_id,
                 {"operation": op.value, "task_id": pc.task_id, "base_version": pc.base_version})
    return get_proposal(pid)


def _pending_duplicate(pc: ProposalCreate, target) -> str | None:
    """A pending proposal of the same kind on the same element is not duplicated (parallel agents)."""
    if pc.source != "agent" or not pc.task_id:
        return None  # only agent-created proposals inside a task are de-duplicated
    if pc.operation not in (Operation.replace_paragraph, Operation.delete_section, Operation.delete_rows):
        return None
    eid = getattr(target, "element_id", None)
    with db.read() as conn:
        for r in conn.execute("SELECT id, target FROM proposals WHERE document_id=? AND operation=?"
                              " AND base_version=? AND status='pending_review'",
                              (pc.document_id, pc.operation.value, pc.base_version)):
            if json.loads(r["target"]).get("element_id") == eid and pc.operation != Operation.delete_rows:
                return r["id"]
    return None


def save_review(pid: str, review: dict) -> None:
    with db.write() as conn:
        row = conn.execute("SELECT validation FROM proposals WHERE id=?", (pid,)).fetchone()
        if row:
            v = json.loads(row["validation"])
            v["review"] = review
            conn.execute("UPDATE proposals SET validation=? WHERE id=?", (_j(v), pid))


# ------------------------------------------------------------------ read
def _hydrate(conn, row) -> dict:
    d = dict(row)
    for k in ("target", "original", "evidence", "validation"):
        d[k] = json.loads(d[k]) if d[k] is not None else None
    alts = conn.execute(
        "SELECT * FROM proposal_alternatives WHERE proposal_id=? ORDER BY id", (d["id"],)
    ).fetchall()
    d["alternatives"] = [
        {"id": a["id"], "content": json.loads(a["content"]), "original": json.loads(a["original"]),
         "explanation": a["explanation"], "validation": json.loads(a["validation"])}
        for a in alts
    ]
    cur = conn.execute(
        "SELECT current_version FROM documents WHERE id=?", (d["document_id"],)
    ).fetchone()
    d["stale"] = bool(cur) and d["base_version"] != cur["current_version"] and d["status"] in (
        "pending_review", "approved")
    return d


def get_proposal(pid: str) -> dict:
    with db.read() as conn:
        row = conn.execute("SELECT * FROM proposals WHERE id=?", (pid,)).fetchone()
        if not row:
            raise ProposalError(404, "not_found", "Proposal not found")
        return _hydrate(conn, row)


def list_proposals(doc_id: str, status: str | None = None) -> list[dict]:
    docs.get_document(doc_id)
    q, args = "SELECT * FROM proposals WHERE document_id=?", [doc_id]
    if status:
        q += " AND status=?"
        args.append(status)
    with db.read() as conn:
        return [_hydrate(conn, r) for r in conn.execute(q + " ORDER BY created_at", args)]


def list_audit(doc_id: str, limit: int = 200) -> list[dict]:
    docs.get_document(doc_id)
    with db.read() as conn:
        rows = conn.execute(
            "SELECT * FROM audit_log WHERE document_id=? ORDER BY id DESC LIMIT ?", (doc_id, limit)
        ).fetchall()
    return [{**dict(r), "metadata": json.loads(r["metadata"])} for r in rows]


# ------------------------------------------------------------------ decide
def approve(pid: str, alternative_id: str, confirm: bool = False, user: str = DEFAULT_USER) -> dict:
    with db.write() as conn:
        row = conn.execute("SELECT * FROM proposals WHERE id=?", (pid,)).fetchone()
        if not row:
            raise ProposalError(404, "not_found", "Proposal not found")
        if row["status"] != "pending_review":
            raise ProposalError(409, "bad_status", f"Proposal is {row['status']}, not pending_review")
        alt = conn.execute(
            "SELECT id FROM proposal_alternatives WHERE proposal_id=? AND id=?", (pid, alternative_id)
        ).fetchone()
        if not alt:
            raise ProposalError(422, "bad_alternative", "Unknown alternative for this proposal")
        if Operation(row["operation"]) in DESTRUCTIVE and not confirm:
            raise ProposalError(400, "confirmation_required", "Destructive operation needs confirm=true")
        conn.execute(
            "INSERT INTO approvals (id, proposal_id, decision, selected_alternative_id, user_id,"
            " token, created_at) VALUES (?,?,?,?,?,?,?)",
            (str(uuid.uuid4()), pid, "approve", alternative_id, user, uuid.uuid4().hex, _now()),
        )
        conn.execute("UPDATE proposals SET status='approved', updated_at=? WHERE id=?", (_now(), pid))
        db.audit(conn, "user", user, "proposal_approved", "proposal", pid, row["document_id"],
                 {"alternative": alternative_id})
    return get_proposal(pid)


def reject(pid: str, reason: str = "", user: str = DEFAULT_USER) -> dict:
    with db.write() as conn:
        row = conn.execute("SELECT * FROM proposals WHERE id=?", (pid,)).fetchone()
        if not row:
            raise ProposalError(404, "not_found", "Proposal not found")
        if row["status"] not in ("pending_review", "approved"):
            raise ProposalError(409, "bad_status", f"Proposal is {row['status']}")
        conn.execute(
            "INSERT INTO approvals (id, proposal_id, decision, user_id, token, reason, created_at)"
            " VALUES (?,?,?,?,?,?,?)",
            (str(uuid.uuid4()), pid, "reject", user, uuid.uuid4().hex, reason, _now()),
        )
        conn.execute("UPDATE proposals SET status='rejected', updated_at=? WHERE id=?", (_now(), pid))
        db.audit(conn, "user", user, "proposal_rejected", "proposal", pid, row["document_id"],
                 {"reason": reason})
    return get_proposal(pid)


# ------------------------------------------------------------------ apply
def apply(
    proposal_ids: list[str], rebase: bool = False, user: str = DEFAULT_USER,
    idempotency_key: str | None = None,
) -> dict:
    """Apply approved proposals (one new immutable version for the whole batch)."""
    if not proposal_ids:
        raise ProposalError(422, "empty", "No proposals to apply")
    scope = "apply:" + ",".join(sorted(proposal_ids))
    fingerprint = hashlib.sha256(_j([sorted(proposal_ids), rebase]).encode()).hexdigest()
    if idempotency_key:
        with db.read() as conn:
            hit = conn.execute(
                "SELECT fingerprint, response FROM idempotency WHERE scope=? AND key=?",
                (scope, idempotency_key),
            ).fetchone()
        if hit:
            if hit["fingerprint"] != fingerprint:
                raise ProposalError(409, "idempotency_mismatch", "Key reused with different request")
            return json.loads(hit["response"])

    failed: tuple[str, str] | None = None
    try:
        result = _apply_tx(proposal_ids, rebase, user, scope, idempotency_key, fingerprint)
    except PatchError as exc:
        failed = (exc.code, str(exc))
        raise ProposalError(409 if exc.code in ("target_changed", "target_missing") else 422,
                            exc.code, str(exc)) from exc
    finally:
        if failed:
            _mark_failed(proposal_ids, failed[1])
    return result


def _mark_failed(ids: list[str], message: str) -> None:
    with db.write() as conn:
        for pid in ids:
            conn.execute(
                "UPDATE proposals SET status='failed', error=?, updated_at=? WHERE id=? AND"
                " status IN ('approved','executing')", (message, _now(), pid))
            db.audit(conn, "system", "executor", "proposal_failed", "proposal", pid, None,
                     {"error": message})


def _check_conflicts(selections: dict, ids: list[str]) -> None:
    """Two proposals in one batch must not touch the same thing (text, cell, row)."""
    seen: set[tuple] = set()
    deleted_rows: set[tuple] = set()
    changed_rows: set[tuple] = set()

    def claim(key: tuple) -> None:
        if key in seen:
            raise ProposalError(409, "conflicting_targets", "Two proposals touch the same element")
        seen.add(key)

    for pid in ids:
        r, _, alt = selections[pid]
        target, content, op = json.loads(r["target"]), json.loads(alt["content"]), r["operation"]
        eid = target.get("element_id") or target.get("after_element_id") or target.get("key")
        if op == "change_cells":
            for ch in content["changes"]:
                claim((eid, "cell", ch["row"], ch["col"]))
                changed_rows.add((eid, ch["row"]))
        elif op == "delete_rows":
            for row in content["rows"]:
                claim((eid, "row", row))
                deleted_rows.add((eid, row))
        else:
            claim((eid, "element"))
    if deleted_rows & changed_rows:
        raise ProposalError(409, "conflicting_targets", "A proposal edits a row another one deletes")


def _apply_tx(ids, rebase, user, scope, idem_key, fingerprint) -> dict:
    with db.write() as conn:
        rows = [conn.execute("SELECT * FROM proposals WHERE id=?", (pid,)).fetchone() for pid in ids]
        if any(r is None for r in rows):
            raise ProposalError(404, "not_found", "Proposal not found")
        doc_ids = {r["document_id"] for r in rows}
        if len(doc_ids) != 1:
            raise ProposalError(422, "mixed_documents", "All proposals must belong to one document")
        doc_id = doc_ids.pop()
        doc_row = conn.execute("SELECT * FROM documents WHERE id=?", (doc_id,)).fetchone()
        current = doc_row["current_version"]

        selections = {}
        for r in rows:
            if r["status"] != "approved":
                raise ProposalError(409, "not_approved", f"{r['id']} is {r['status']}, not approved")
            appr = conn.execute(
                "SELECT * FROM approvals WHERE proposal_id=? AND decision='approve'"
                " ORDER BY created_at DESC LIMIT 1", (r["id"],)).fetchone()
            if not appr or appr["consumed_at"]:
                raise ProposalError(409, "approval_consumed", f"Approval for {r['id']} already used")
            alt = conn.execute(
                "SELECT * FROM proposal_alternatives WHERE proposal_id=? AND id=?",
                (r["id"], appr["selected_alternative_id"])).fetchone()
            if not alt:
                raise ProposalError(409, "alternative_mismatch", "Approved alternative missing")
            if r["base_version"] != current and not rebase:
                raise ProposalError(
                    409, "stale_base_version",
                    f"{r['id']} was made on v{r['base_version']} but the document is at v{current}")
            selections[r["id"]] = (r, appr, alt)

        _check_conflicts(selections, ids)
        # cell edits use base-version row numbers: apply them before any row deletion
        order = {"change_cells": 0, "delete_rows": 2}
        ids = sorted(ids, key=lambda i: order.get(selections[i][0]["operation"], 1))

        _, canon = docs.load_version(doc_id, current)
        for pid in ids:
            r, _, alt = selections[pid]
            canon = executor.apply_operation(
                canon, r["operation"], json.loads(r["target"]), json.loads(alt["original"]),
                json.loads(alt["content"]))

        new_version = current + 1
        key = f"documents/{doc_id}/v{new_version}.json"
        payload = canon.model_dump_json()
        (get_settings().data_dir / key).write_text(payload, encoding="utf-8")
        now = _now()
        conn.execute(
            "INSERT INTO document_versions (id, document_id, version_number, storage_key,"
            " checksum, note, created_by, created_at) VALUES (?,?,?,?,?,?,?,?)",
            (str(uuid.uuid4()), doc_id, new_version, key,
             hashlib.sha256(payload.encode()).hexdigest(),
             f"Applied {', '.join(ids)}", user, now))
        conn.execute(
            "UPDATE documents SET current_version=?, title=?, language=?, updated_at=? WHERE id=?",
            (new_version, canon.info.title, canon.info.language, now, doc_id))
        for pid in ids:
            r, appr, alt = selections[pid]
            conn.execute("UPDATE approvals SET consumed_at=? WHERE id=?", (now, appr["id"]))
            conn.execute("UPDATE proposals SET status='applied', updated_at=? WHERE id=?", (now, pid))
            conn.execute(
                "INSERT INTO applied_changes (id, proposal_id, document_id, document_version,"
                " operation_result, applied_at) VALUES (?,?,?,?,?,?)",
                (str(uuid.uuid4()), pid, doc_id, new_version,
                 _j({"operation": r["operation"], "alternative": alt["id"]}), now))
            db.audit(conn, "user", user, "proposal_applied", "proposal", pid, doc_id,
                     {"version": new_version, "alternative": alt["id"], "rebased": r["base_version"] != current})
        result = {"document_id": doc_id, "version": new_version, "applied": list(ids)}
        if idem_key:
            conn.execute(
                "INSERT INTO idempotency (scope, key, fingerprint, response, created_at)"
                " VALUES (?,?,?,?,?)", (scope, idem_key, fingerprint, _j(result), now))
        return result


def load_canon(doc_id: str, version: int | None = None) -> CanonicalDocument:
    return docs.load_version(doc_id, version)[1]


def add_alternatives(pid: str, items: list[dict], user: str = DEFAULT_USER) -> dict:
    """Append alternatives to a pending proposal (text operations). Validated like new ones."""
    p = get_proposal(pid)
    if p["status"] != "pending_review":
        raise ProposalError(409, "bad_status", f"Proposal is {p['status']}, not pending_review")
    op = Operation(p["operation"])
    if op != Operation.replace_paragraph:
        raise ProposalError(422, "unsupported", "Only text replacements can be regenerated")
    n = len(p["alternatives"])
    with db.write() as conn:
        for i, it in enumerate(items, n + 1):
            content = parse_content(op, it["text"]).model_dump()
            status, issues = fact_preservation(str(p["original"]), content["text"])
            conn.execute(
                "INSERT INTO proposal_alternatives (proposal_id, id, content, original, explanation,"
                " validation) VALUES (?,?,?,?,?,?)",
                (pid, f"ALT-{i:03d}", _j(content), _j(p["original"]), it.get("explanation", ""),
                 _j({"schema_valid": True, "fact_preservation": status, "issues": issues})))
        conn.execute("UPDATE proposals SET updated_at=? WHERE id=?", (_now(), pid))
        db.audit(conn, "agent", "regenerate", "alternatives_added", "proposal", pid,
                 p["document_id"], {"count": len(items)})
    return get_proposal(pid)


def manual_edit(pid: str, content: dict | str, user: str = DEFAULT_USER) -> dict:
    """A human's own wording becomes a NEW proposal (validated like any other); the original is cancelled."""
    old = get_proposal(pid)
    if old["status"] != "pending_review":
        raise ProposalError(409, "bad_status", f"Proposal is {old['status']}, not pending_review")
    new = create_proposal(ProposalCreate(
        document_id=old["document_id"], base_version=old["base_version"], operation=Operation(old["operation"]),
        target=old["target"], alternatives=[{"content": content, "explanation": "Modification manuelle"}],
        rationale=f"Modification manuelle de {pid}. " + (old["rationale"] or ""), evidence=old["evidence"],
        source="manual"), actor=user)
    with db.write() as conn:
        conn.execute("UPDATE proposals SET status='cancelled', error=?, updated_at=? WHERE id=?",
                     (f"Remplacée par la proposition manuelle {new['id']}", _now(), pid))
        db.audit(conn, "user", user, "proposal_replaced_by_manual", "proposal", pid, old["document_id"], {"new": new["id"]})
    return new
