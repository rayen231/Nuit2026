import asyncio
import hashlib
import json
import re
import uuid
from datetime import UTC, datetime
from pathlib import Path, PurePath

from app import db
from app.config import get_settings
from document_engine.canonical import CanonicalDocument
from document_engine.enrich import enrich_with_vision
from document_engine.pipeline import process

DEFAULT_USER = "demo-user"


class NotFound(LookupError):
    pass


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _safe_name(name: str) -> str:
    base = PurePath(name).name or "document"
    return re.sub(r"[^\w.\- ]", "_", base)[:120]


def _doc_dir(doc_id: str) -> Path:
    return get_settings().data_dir / "documents" / doc_id


def _row_to_doc(row) -> dict:
    d = dict(row)
    d["families"] = json.loads(d["families"])
    d["flags"] = json.loads(d["flags"])
    return d


async def create_document(filename: str, raw: bytes, analyzer=None) -> dict:
    """Validate, extract (+ vision for images/scans) and store an upload as version 0.
    The original file is never modified."""
    name = _safe_name(filename)
    det, canon = await asyncio.to_thread(process, name, raw, get_settings().max_upload_bytes)
    if any(e.type == "image" and e.data.get("pending_analysis") for e in canon.elements):
        from app.vision import analyze_image
        await enrich_with_vision(canon, analyzer or analyze_image)
    doc_id, version_id = str(uuid.uuid4()), str(uuid.uuid4())
    folder = _doc_dir(doc_id)
    folder.mkdir(parents=True, exist_ok=True)
    original_key = f"documents/{doc_id}/original{PurePath(name).suffix.lower()}"
    version_key = f"documents/{doc_id}/v0.json"
    base = get_settings().data_dir
    (base / original_key).write_bytes(raw)
    for el in canon.elements:  # persist image assets next to the document (served read-only)
        if el.type == "image" and el.id in canon._assets:
            ext = {"image/png": "png", "image/jpeg": "jpg", "image/gif": "gif", "image/webp": "webp"}.get(
                canon._asset_mimes.get(el.id, ""), "bin")
            akey = f"documents/{doc_id}/assets/{el.id}.{ext}"
            (base / akey).parent.mkdir(parents=True, exist_ok=True)
            (base / akey).write_bytes(canon._assets[el.id])
            el.data["asset"] = akey
            el.data["mime"] = canon._asset_mimes.get(el.id)
    canonical_json = canon.model_dump_json()
    (base / version_key).write_text(canonical_json, encoding="utf-8")
    now = _now()
    with db.write() as conn:
        conn.execute(
            "INSERT INTO documents (id, name, mime_type, source_format, detected_family, families,"
            " flags, title, language, page_count, original_key, current_version, status,"
            " created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,0,'ready',?,?)",
            (
                doc_id, name, det.mime, det.format, det.primary_family, json.dumps(det.families),
                json.dumps(det.flags), canon.info.title, canon.info.language,
                canon.info.page_count, original_key, now, now,
            ),
        )
        conn.execute(
            "INSERT INTO document_versions (id, document_id, version_number, storage_key,"
            " checksum, note, created_by, created_at) VALUES (?,?,0,?,?,?,?,?)",
            (
                version_id, doc_id, version_key,
                hashlib.sha256(canonical_json.encode()).hexdigest(),
                "Initial extraction of the uploaded file", "system", now,
            ),
        )
        db.audit(conn, "user", DEFAULT_USER, "document_uploaded", "document", doc_id, doc_id,
                 {"name": name, "format": det.format, "families": det.families})
    return get_document(doc_id)


def list_documents() -> list[dict]:
    with db.read() as conn:
        rows = conn.execute("SELECT * FROM documents ORDER BY created_at DESC").fetchall()
    return [_row_to_doc(r) for r in rows]


def get_document(doc_id: str) -> dict:
    with db.read() as conn:
        row = conn.execute("SELECT * FROM documents WHERE id=?", (doc_id,)).fetchone()
    if not row:
        raise NotFound(doc_id)
    return _row_to_doc(row)


def list_versions(doc_id: str) -> list[dict]:
    get_document(doc_id)
    with db.read() as conn:
        rows = conn.execute(
            "SELECT id, version_number, checksum, note, created_by, created_at"
            " FROM document_versions WHERE document_id=? ORDER BY version_number DESC",
            (doc_id,),
        ).fetchall()
    return [dict(r) for r in rows]


def load_version(doc_id: str, version: int | None = None) -> tuple[int, CanonicalDocument]:
    doc = get_document(doc_id)
    number = doc["current_version"] if version is None else version
    with db.read() as conn:
        row = conn.execute(
            "SELECT storage_key FROM document_versions WHERE document_id=? AND version_number=?",
            (doc_id, number),
        ).fetchone()
    if not row:
        raise NotFound(f"{doc_id} v{number}")
    path = get_settings().data_dir / row["storage_key"]
    return number, CanonicalDocument.model_validate_json(path.read_text(encoding="utf-8"))


ATTACH_MIMES = {"image/png": "png", "image/jpeg": "jpg", "image/webp": "webp", "image/gif": "gif"}


def create_attachment(doc_id: str, filename: str, raw: bytes) -> dict:
    """Store an image attached to the chat of a document (read-only; used for vision questions)."""
    get_document(doc_id)
    from document_engine.detect import detect

    det = detect(filename, raw, get_settings().max_upload_bytes)
    if det.mime not in ATTACH_MIMES:
        raise ValueError("Only PNG, JPEG, WebP or GIF images can be attached")
    aid = f"ATT-{uuid.uuid4().hex[:8].upper()}"
    key = f"attachments/{aid}.{ATTACH_MIMES[det.mime]}"
    (get_settings().data_dir / key).parent.mkdir(parents=True, exist_ok=True)
    (get_settings().data_dir / key).write_bytes(raw)
    with db.write() as conn:
        conn.execute("INSERT INTO attachments (id, session_id, filename, mime, storage_key, created_at)"
                     " VALUES (?,?,?,?,?,?)", (aid, doc_id, _safe_name(filename), det.mime, key, _now()))
        db.audit(conn, "user", DEFAULT_USER, "attachment_added", "attachment", aid, doc_id, {"mime": det.mime})
    return {"id": aid, "filename": _safe_name(filename), "mime": det.mime}


def get_attachment(aid: str) -> dict:
    with db.read() as conn:
        r = conn.execute("SELECT * FROM attachments WHERE id=?", (aid,)).fetchone()
    if not r:
        raise NotFound(aid)
    return dict(r)
