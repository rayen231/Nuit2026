"""Findings: evidence-backed observations. Every quote is verified against the document."""
import difflib
import json
import re
import unicodedata
import uuid
from datetime import UTC, datetime
from typing import Literal

from pydantic import BaseModel, Field, field_validator

from app import db
from document_engine.canonical import CanonicalDocument

FindingType = Literal[
    "contradiction", "missing_info", "clarity", "language", "structure", "data_quality",
    "completeness", "unsupported_claim", "prompt_injection", "other",
]


class EvidenceIn(BaseModel):
    element_id: str
    quote: str = Field(min_length=3)
    explanation: str = ""


DIMENSIONS = ("completeness", "clarity", "consistency", "accuracy", "structure", "language",
              "formatting", "relevance")


class FindingIn(BaseModel):
    finding_type: FindingType = "other"
    dimension: str | None = None
    severity: Literal["low", "medium", "high"] = "medium"

    @field_validator("finding_type", mode="before")
    @classmethod
    def _tolerant_type(cls, v: object) -> object:
        """Weak models invent labels: normalise, and fall back to 'other' instead of failing."""
        t = str(v or "other").strip().lower().replace(" ", "_").replace("-", "_")
        return t if t in FindingType.__args__ else "other"

    @field_validator("dimension", mode="before")
    @classmethod
    def _tolerant_dimension(cls, v: object) -> object:
        d = str(v or "").strip().lower()
        return d if d in DIMENSIONS else None

    @field_validator("severity", mode="before")
    @classmethod
    def _tolerant_severity(cls, v: object) -> object:
        s = str(v or "medium").strip().lower()
        return {"élevée": "high", "haute": "high", "critical": "high", "moyenne": "medium",
                "faible": "low", "basse": "low"}.get(s, s if s in ("low", "medium", "high") else "medium")

    description: str = Field(min_length=5)
    evidence: list[EvidenceIn] = Field(min_length=1)
    confidence: float | None = Field(default=None, ge=0, le=1)


class FindingError(ValueError):
    pass


def element_text(el) -> str:
    """Full searchable text of an element (tables: every cell, not just the preview)."""
    rows = el.data.get("rows") if el.type == "table" else None
    return "\n".join(" | ".join(r) for r in rows) if rows else el.content


def _fold(s: str) -> str:
    s = unicodedata.normalize("NFKC", s).replace(" ", " ").replace(" ", " ")
    return re.sub(r"\s+", " ", s).strip().casefold()


def verify_evidence(canon: CanonicalDocument, evidence: list[EvidenceIn]) -> list[dict]:
    """Deterministic evidence-location check: element exists and quote appears verbatim."""
    out = []
    for ev in evidence:
        el = canon.by_id(ev.element_id)
        if el is None:
            raise FindingError(f"Evidence element '{ev.element_id}' does not exist in this document")
        if _fold(ev.quote) not in _fold(element_text(el)):
            raise FindingError(
                f"Quote not found verbatim in {ev.element_id}. Copy the exact text from the "
                f"document (element content starts: '{el.content[:80]}')")
        out.append({**ev.model_dump(), "verified": True, "location": el.source.locator})
    return out


def create_finding(doc_id: str, canon: CanonicalDocument, f: FindingIn, task_id: str | None,
                   agent: str | None) -> dict:
    evidence = verify_evidence(canon, f.evidence)
    dup = find_duplicate(doc_id, f, evidence)
    if dup:
        return {**dup, "deduplicated": True}
    fid = f"FND-{uuid.uuid4().hex[:8].upper()}"
    now = datetime.now(UTC).isoformat()
    with db.write() as conn:
        conn.execute(
            "INSERT INTO findings (id, document_id, task_id, agent, finding_type, severity,"
            " description, evidence, confidence, status, dimension, created_at) VALUES (?,?,?,?,?,?,?,?,?,'open',?,?)",
            (fid, doc_id, task_id, agent, f.finding_type, f.severity, f.description,
             json.dumps(evidence, ensure_ascii=False), f.confidence, f.dimension, now))
        db.audit(conn, "agent", agent or "agent", "finding_created", "finding", fid, doc_id,
                 {"type": f.finding_type, "severity": f.severity, "task_id": task_id})
    return get_finding(fid)


def _row(r) -> dict:
    d = dict(r)
    d["evidence"] = json.loads(d["evidence"])
    d["review"] = json.loads(d["review"]) if d.get("review") else None
    return d


def find_duplicate(doc_id: str, f: FindingIn, evidence: list[dict]) -> dict | None:
    """Aggregation across parallel agents: same issue on the same evidence is recorded once."""
    elems = {e["element_id"] for e in evidence}
    for existing in list_findings(doc_id):
        if existing["status"] in ("dismissed", "resolved"):
            continue
        shared = elems & {e["element_id"] for e in existing["evidence"]}
        similar = difflib.SequenceMatcher(None, _fold(f.description), _fold(existing["description"])).ratio()
        if (shared and similar >= 0.55) or similar >= 0.85:
            return existing
    return None


def save_review(fid: str, review: dict) -> None:
    with db.write() as conn:
        conn.execute("UPDATE findings SET review=? WHERE id=?", (json.dumps(review, ensure_ascii=False), fid))


def get_finding(fid: str) -> dict:
    with db.read() as conn:
        r = conn.execute("SELECT * FROM findings WHERE id=?", (fid,)).fetchone()
    if not r:
        raise LookupError(fid)
    return _row(r)


def list_findings(doc_id: str, status: str | None = None) -> list[dict]:
    q, args = "SELECT * FROM findings WHERE document_id=?", [doc_id]
    if status:
        q += " AND status=?"
        args.append(status)
    with db.read() as conn:
        return [_row(r) for r in conn.execute(q + " ORDER BY created_at", args)]


def set_status(fid: str, status: Literal["open", "acknowledged", "dismissed", "resolved"]) -> dict:
    get_finding(fid)
    with db.write() as conn:
        conn.execute("UPDATE findings SET status=? WHERE id=?", (status, fid))
        db.audit(conn, "user", "demo-user", "finding_status_changed", "finding", fid, None,
                 {"status": status})
    return get_finding(fid)
