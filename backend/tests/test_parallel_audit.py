"""Stage 6: parallel specialists, dedup, independent review, synthesis (scripted, no network)."""
import json
import re
import time
from pathlib import Path

import pytest

from app.llm.chain import ModelChain, Slot
from app.tasks import service
from intelligence.orchestrator import DocBundle, _fallback_plan, _guard
from intelligence.schemas import Plan, PlanTask
from tests.fakes import RoutedChat, tool_call

FIX = Path(__file__).resolve().parents[2] / "fixtures"
PLAN = json.dumps({"strategy": "parallel", "complexity": "complex", "rationale": "audit complet",
                   "tasks": [{"agent": a, "goal": "Audit", "document_ids": []}
                             for a in ("quality", "consistency", "completeness")]})


def reviewer_step(messages):
    from langchain_core.messages import AIMessage
    text = " ".join(str(m.content) for m in messages)
    ids = list(dict.fromkeys(re.findall(r"(?:FND|PROP)-[0-9A-F]{8}", text)))
    first_prop = next((i for i in ids if i.startswith("PROP")), None)
    verdicts = [{"id": i, "verdict": "unsupported" if i == first_prop else "supported",
                 "reason": "Vérifié dans le texte."} for i in ids]
    return AIMessage(content=json.dumps({"verdicts": verdicts}))


@pytest.fixture
def doc(client):
    return client.post("/documents/upload", files={"file": ("rapport_projet.md", (FIX / "rapport_projet.md").read_bytes())}).json()


def element(client, doc, needle):
    return next(e for e in client.get(f"/documents/{doc['id']}/structure").json()["elements"] if needle in e["content"])


def wait(client, tid, timeout=20):
    end = time.time() + timeout
    while time.time() < end:
        t = client.get(f"/tasks/{tid}").json()
        if t["status"] not in ("queued", "running", "created"):
            return t
        time.sleep(0.05)
    raise AssertionError("timeout")


def test_full_audit_runs_three_agents_in_parallel_then_reviews(client, doc, monkeypatch):
    a, b = element(client, doc, "créée le 12 mars 2019"), element(client, doc, "fondation en 2018")
    intro = element(client, doc, "Ce rapport présente")
    contradiction = {"finding_type": "contradiction", "severity": "high", "dimension": "consistency",
                     "description": "Date de création contradictoire : 2019 contre 2018.",
                     "evidence": [{"element_id": a["id"], "quote": "créée le 12 mars 2019"},
                                  {"element_id": b["id"], "quote": "fondation en 2018"}]}
    routes = {
        "main orchestrator of DocAgent": [PLAN],
        "Content Quality Agent": [
            tool_call("report_finding", {**contradiction, "finding_type": "other", "dimension": "clarity",
                      "description": "La date de création est contradictoire (2019 / 2018)."}, "q1"),  # duplicate of consistency
            tool_call("propose_replace_paragraph", {"element_id": intro["id"], "rationale": "Plus clair",
                      "alternatives": ["Ce rapport présente les actions menées en 2025, le budget et le calendrier."]}, "q2"),
            '{"summary": "Qualité rédactionnelle correcte, une phrase clarifiée."}'],
        "Consistency Agent": [tool_call("report_finding", contradiction, "c1"),
                              '{"summary": "Contradiction de date détectée."}'],
        "Completeness Agent": [
            tool_call("report_finding", {"finding_type": "missing_info", "severity": "medium", "dimension": "completeness",
                      "description": "Aucune section Risques ni Conclusion.",
                      "evidence": [{"element_id": element(client, doc, "Calendrier")["id"], "quote": "Calendrier"}]}, "p1"),
            tool_call("propose_insert_section", {"heading": "Risques", "paragraphs": ["À compléter."],
                      "rationale": "Section manquante", "after_element_id": element(client, doc, "Calendrier")["id"]}, "p2"),
            '{"summary": "Sections Risques et Conclusion manquantes."}'],
        "Independent Review Agent": [reviewer_step],
        "writing the final answer": ["Audit terminé : une contradiction de date, une section manquante. Les propositions attendent votre relecture."],
    }
    model = RoutedChat(routes=routes, delay=0.15)
    monkeypatch.setattr(service, "get_model_chain",
                        lambda role, tools=None, emit=None: ModelChain([Slot("fake:model", model, model)], emit=emit))
    t = client.post("/tasks", json={"document_id": doc["id"], "message": "Fais un audit complet de ce rapport"}).json()
    done = wait(client, t["id"])
    assert done["status"] == "completed", done
    assert done["plan"]["strategy"] == "parallel" and len(done["plan"]["tasks"]) == 3
    # real parallelism, within the cap of 3
    assert 2 <= model.state["peak"] <= 3
    kids = client.get(f"/tasks/{t['id']}/agents").json()
    assert sorted(k["agent"] for k in kids) == ["completeness", "consistency", "quality"]
    assert all(k["status"] == "completed" for k in kids)
    # aggregation: the duplicate finding from the quality agent was merged, not repeated
    findings = client.get(f"/documents/{doc['id']}/findings").json()
    assert len(findings) == 2 and {f["finding_type"] for f in findings} == {"contradiction", "missing_info"}
    proposals = client.get(f"/documents/{doc['id']}/proposals").json()
    assert {p["operation"] for p in proposals} == {"replace_paragraph", "insert_section"}
    # independent review stored on every item, by the reviewer slot
    assert all(f["review"] and f["review"]["verdict"] == "supported" for f in findings)
    reviews = [p["validation"].get("review") for p in proposals]
    assert all(reviews) and {r["verdict"] for r in reviews} == {"supported", "unsupported"}
    # events + unified answer
    sse = client.get(f"/tasks/{t['id']}/events").text
    for name in ("review_result", "agent_started", "task_completed"):
        assert name in sse
    assert done["output"]["answer"].startswith("Audit terminé")
    assert done["output"]["review"]["unsupported"] == 1
    # invariant: still nothing applied
    assert client.get(f"/documents/{doc['id']}").json()["current_version"] == 0


def test_review_failure_does_not_fail_the_task(client, doc, monkeypatch):
    c = element(client, doc, "fondation en 2018")
    routes = {
        "main orchestrator of DocAgent": [json.dumps({"strategy": "single_agent", "complexity": "medium", "tasks": [
            {"agent": "consistency", "goal": "x", "document_ids": []}]})],
        "Consistency Agent": [tool_call("report_finding", {"finding_type": "contradiction", "severity": "low",
                              "description": "Date à vérifier dans le document", "evidence": [{"element_id": c["id"], "quote": "fondation en 2018"}]}, "c1"),
                              '{"summary": "ok"}'],
        "Independent Review Agent": [RuntimeError("groq down")] * 4,
    }
    model = RoutedChat(routes=routes)
    monkeypatch.setattr(service, "get_model_chain",
                        lambda role, tools=None, emit=None: ModelChain([Slot("fake:model", model, model)], emit=emit))
    t = client.post("/tasks", json={"document_id": doc["id"], "message": "Vérifie la cohérence"}).json()
    done = wait(client, t["id"])
    assert done["status"] == "completed"
    assert client.get(f"/documents/{doc['id']}/findings").json()[0]["review"] is None
    assert "review_result" in client.get(f"/tasks/{t['id']}/events").text


def test_guard_caps_and_dedupes_tasks_and_downgrades_single_parallel():
    from document_engine.canonical import CanonicalDocument, DocumentInfo, ElementBuilder
    b = ElementBuilder()
    b.add("paragraph", "x")
    d = DocBundle("D1", 0, CanonicalDocument(info=DocumentInfo(source_format="md", families=["textual"]), elements=b.elements), {"name": "n"})
    many = Plan(strategy="parallel", complexity="complex", tasks=[PlanTask(agent=a, goal="g", document_ids=["D1"])
                for a in ("quality", "quality", "consistency", "completeness", "textual_document", "structured_data", "ghost")])
    g = _guard(many, "audit", [d])
    assert [t.agent for t in g.tasks] == ["quality", "consistency", "completeness", "textual_document"]  # dedup, eligible, cap 4
    one = _guard(Plan(strategy="parallel", complexity="complex", tasks=[PlanTask(agent="quality", goal="g")]), "audit", [d])
    assert one.strategy == "single_agent"
    assert _fallback_plan("Fais un audit complet", [d]).strategy == "parallel"


def test_quality_report_dimensions_are_explained_by_findings_not_scores(client, doc, monkeypatch):
    test_full_audit_runs_three_agents_in_parallel_then_reviews(client, doc, monkeypatch)
    q = client.get(f"/documents/{doc['id']}/quality").json()
    dims = {d["dimension"]: d for d in q["dimensions"]}
    assert dims["consistency"]["status"] == "issues_found" and dims["consistency"]["severity"]["high"] == 1
    assert dims["completeness"]["status"] == "issues_found"
    assert dims["language"]["status"] == "no_issues_found" and "quality" in dims["language"]["covered_by"]
    assert dims["formatting"]["status"] == "no_issues_found"  # quality agent covers it, nothing found
    assert dims["relevance"]["status"] in ("issues_found", "no_issues_found")  # completeness covers relevance
    assert not any("score" in d for d in q["dimensions"])


def test_review_records_whether_it_was_really_independent(client, doc, monkeypatch):
    test_full_audit_runs_three_agents_in_parallel_then_reviews(client, doc, monkeypatch)
    f = client.get(f"/documents/{doc['id']}/findings").json()[0]
    # the fake slot is "fake:model": a provider that is not the authors' configured provider -> independent
    assert f["review"]["independent"] is True and f["review"]["reviewer"] == "fake:model"
