"""Quality framework (spec section 17): explicit dimensions, findings-based, never a made-up score."""

from app import db
from app.documents import service as docs
from app.findings import service as findings
from app.findings.service import DIMENSIONS
from intelligence.registry import AGENT_REGISTRY

TYPE_TO_DIMENSION = {
    "contradiction": "consistency", "missing_info": "completeness", "completeness": "completeness",
    "clarity": "clarity", "language": "language", "structure": "structure", "data_quality": "accuracy",
    "unsupported_claim": "accuracy",
}
QUESTIONS = {
    "completeness": "Les éléments requis sont-ils présents ?", "clarity": "Le contenu est-il compréhensible ?",
    "consistency": "Les affirmations et valeurs sont-elles compatibles ?", "accuracy": "Les affirmations sont-elles étayées ?",
    "structure": "Le document est-il logiquement organisé ?", "language": "La langue est-elle correcte ?",
    "formatting": "La présentation est-elle homogène ?", "relevance": "Le contenu répond-il à son objectif ?",
}


def quality_report(doc_id: str) -> dict:
    docs.get_document(doc_id)
    with db.read() as conn:
        ran = [dict(r) for r in conn.execute(
            "SELECT agent, status, completed_at FROM tasks WHERE kind='agent' AND status='completed'"
            " AND session_id=?", (doc_id,))]
    covered: dict[str, set[str]] = {}
    for r in ran:
        spec = AGENT_REGISTRY.get(r["agent"])
        for d in (spec.dimensions if spec else []):
            covered.setdefault(d, set()).add(r["agent"])
    items = [f for f in findings.list_findings(doc_id) if f["status"] not in ("dismissed", "resolved")]
    out = []
    for dim in DIMENSIONS:
        fs = [f for f in items if (f.get("dimension") or TYPE_TO_DIMENSION.get(f["finding_type"])) == dim]
        sev = {s: sum(1 for f in fs if f["severity"] == s) for s in ("high", "medium", "low")}
        if fs:
            status = "issues_found"
        elif dim in covered:
            status = "no_issues_found"
        else:
            status = "not_assessed"
        out.append({"dimension": dim, "question": QUESTIONS[dim], "status": status, "findings": len(fs),
                    "severity": sev, "covered_by": sorted(covered.get(dim, [])),
                    "finding_ids": [f["id"] for f in fs]})
    return {"document_id": doc_id, "dimensions": out,
            "note": "Pas de score numérique : chaque dimension est expliquée par des constats avec preuves. "
                    "'not_assessed' = aucun agent n'a couvert cette dimension."}
