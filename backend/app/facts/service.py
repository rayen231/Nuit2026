"""Persisted document facts (per document version), traceable to source elements."""
import json

from app import db
from document_engine.canonical import CanonicalDocument
from document_engine.facts import Fact, extract_document_facts


def get_facts(doc_id: str, version: int, canon: CanonicalDocument) -> list[Fact]:
    """Facts of one version: read from the table, extracting + storing them on first use."""
    with db.read() as conn:
        rows = conn.execute("SELECT metadata FROM document_facts WHERE document_id=? AND version=? ORDER BY id",
                            (doc_id, version)).fetchall()
    if rows:
        return [Fact(**json.loads(r["metadata"])) for r in rows]
    facts = extract_document_facts(canon)
    with db.write() as conn:
        for f in facts:
            conn.execute(
                "INSERT OR IGNORE INTO document_facts (document_id, version, fact_type, normalized_value, label,"
                " source_element_id, context, metadata) VALUES (?,?,?,?,?,?,?,?)",
                (doc_id, version, f.type, str(f.value), f.label, f.element_id, f.context,
                 json.dumps(f.to_dict(), ensure_ascii=False)))
    return facts


def list_facts(doc_id: str, version: int | None = None) -> list[dict]:
    with db.read() as conn:
        cur = conn.execute("SELECT current_version FROM documents WHERE id=?", (doc_id,)).fetchone()
        v = version if version is not None else (cur["current_version"] if cur else 0)
        rows = conn.execute("SELECT metadata FROM document_facts WHERE document_id=? AND version=? ORDER BY id",
                            (doc_id, v)).fetchall()
    return [json.loads(r["metadata"]) for r in rows]
