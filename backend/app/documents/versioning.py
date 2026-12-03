"""Version operations that never mutate history: restore (creates a NEW version) and diff."""
import hashlib
import uuid
from datetime import UTC, datetime

from app import db
from app.config import get_settings
from app.documents import service as docs


def restore_version(doc_id: str, target: int, user: str = docs.DEFAULT_USER) -> dict:
    """Make an earlier version current again by copying it into a new immutable version."""
    doc = docs.get_document(doc_id)
    _, canon = docs.load_version(doc_id, target)  # NotFound if missing
    payload = canon.model_dump_json()
    with db.write() as conn:
        cur = conn.execute("SELECT current_version FROM documents WHERE id=?", (doc_id,)).fetchone()["current_version"]
        if target == cur:
            raise ValueError("This version is already the current one")
        new = cur + 1
        key = f"documents/{doc_id}/v{new}.json"
        (get_settings().data_dir / key).write_text(payload, encoding="utf-8")
        now = datetime.now(UTC).isoformat()
        conn.execute(
            "INSERT INTO document_versions (id, document_id, version_number, storage_key, checksum, note,"
            " created_by, created_at) VALUES (?,?,?,?,?,?,?,?)",
            (str(uuid.uuid4()), doc_id, new, key, hashlib.sha256(payload.encode()).hexdigest(),
             f"Restored from v{target}", user, now))
        conn.execute("UPDATE documents SET current_version=?, title=?, language=?, updated_at=? WHERE id=?",
                     (new, canon.info.title, canon.info.language, now, doc_id))
        db.audit(conn, "user", user, "version_restored", "document", doc_id, doc_id,
                 {"from": target, "previous_current": cur, "new_version": new})
    return {"document_id": doc["id"], "version": new, "restored_from": target}


def diff_versions(doc_id: str, a: int, b: int) -> dict:
    """Element-level changes between two versions (by stable element id)."""
    _, ca = docs.load_version(doc_id, a)
    _, cb = docs.load_version(doc_id, b)
    ea, eb = {e.id: e for e in ca.elements}, {e.id: e for e in cb.elements}
    changes = []
    for eid, e in eb.items():
        if eid not in ea:
            changes.append({"kind": "added", "element_id": eid, "type": e.type, "after": e.content})
        elif ea[eid].content != e.content or ea[eid].data.get("rows") != e.data.get("rows"):
            changes.append({"kind": "modified", "element_id": eid, "type": e.type, "before": ea[eid].content,
                            "after": e.content, "location": e.source.locator})
    for eid, e in ea.items():
        if eid not in eb:
            changes.append({"kind": "removed", "element_id": eid, "type": e.type, "before": e.content})
    if ca.info.title != cb.info.title:
        changes.append({"kind": "metadata", "element_id": "title", "type": "metadata", "before": ca.info.title, "after": cb.info.title})
    return {"from": a, "to": b, "changes": changes}
