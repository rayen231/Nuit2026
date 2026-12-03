"""Stage 9: report vs budget spreadsheet: deterministic facts + cross-document agent (scripted)."""
import json
import time
from pathlib import Path

import pytest

from app.llm.chain import ModelChain, Slot
from app.tasks import service
from tests.fakes import RoutedChat, tool_call

FIX = Path(__file__).resolve().parents[2] / "fixtures"


@pytest.fixture
def docs(client):
    r = client.post("/documents/upload", files={"file": ("rapport_projet.md", (FIX / "rapport_projet.md").read_bytes())}).json()
    b = client.post("/documents/upload", files={"file": ("budget_projet.xlsx", (FIX / "budget_projet.xlsx").read_bytes())}).json()
    return r, b


def element(client, doc, needle):
    return next(e for e in client.get(f"/documents/{doc['id']}/structure").json()["elements"] if needle in e["content"])


def wait(client, tid):
    for _ in range(300):
        t = client.get(f"/tasks/{tid}").json()
        if t["status"] not in ("queued", "running", "created"):
            return t
        time.sleep(0.05)
    raise AssertionError("timeout")


def test_facts_are_persisted_and_traceable(client, docs):
    report, _ = docs
    facts = client.get(f"/documents/{report['id']}/facts").json()
    budget = next(f for f in facts if f["value"] == 48000)
    assert budget["type"] == "amount" and budget["element_id"] and "48 000" in budget["context"]
    assert client.get(f"/documents/{report['id']}/facts").json() == facts  # second call served from the table


def test_cross_document_agent_finds_conflicts_with_evidence_from_both_documents(client, docs, monkeypatch):
    report, budget = docs
    r_total = element(client, report, "budget total")
    table = next(e for e in client.get(f"/documents/{budget['id']}/structure").json()["elements"] if e["type"] == "table" and e["data"]["sheet"] == "Budget")
    plan = json.dumps({"strategy": "single_agent", "complexity": "complex", "tasks": [
        {"agent": "cross_document", "goal": "Compare le rapport et le budget", "document_ids": [report["id"], budget["id"]]}]})
    routes = {
        "main orchestrator of DocAgent": [plan],
        "Cross-Document Consistency Agent": [
            tool_call("list_documents", {}, "a"),
            tool_call("compare_extracted_facts", {"document_a": report["id"], "document_b": budget["id"]}, "b"),
            tool_call("report_cross_finding", {"finding_type": "contradiction", "severity": "high",
                "description": "Le budget total du rapport (48 000 euros) diffère du total du classeur budgétaire (55 200 euros).",
                "evidence": [{"document_id": report["id"], "element_id": r_total["id"], "quote": "48 000 euros"},
                             {"document_id": budget["id"], "element_id": table["id"], "quote": "Total | 55200"}]}, "c"),
            tool_call("report_cross_finding", {"finding_type": "contradiction", "severity": "high",
                "description": "Chiffre inventé en preuve", "evidence": [
                    {"document_id": budget["id"], "element_id": table["id"], "quote": "Total | 99999"}]}, "d"),
            tool_call("propose_replace_in_document", {"document_id": report["id"], "element_id": r_total["id"],
                "rationale": "Aligner sur le classeur budgétaire (à confirmer)",
                "alternatives": [r_total["content"].replace("48 000", "55 200")],
                "sources": [{"document_id": budget["id"], "element_id": table["id"], "quote": "Total | 55200"}]}, "e"),
            tool_call("propose_cells_in_document", {"document_id": budget["id"], "element_id": table["id"],
                "rationale": "Test colonne inconnue", "changes": [{"row": 4, "column": "Inconnue", "value": "1"}]}, "f"),
            '```json\n{"summary": "Écart de 7 200 euros entre le rapport et le classeur budgétaire."}\n```'],
        "Independent Review Agent": ['```json\n{"verdicts": []}\n```'],
    }
    model = RoutedChat(routes=routes)
    monkeypatch.setattr(service, "get_model_chain", lambda role, tools=None, emit=None: ModelChain([Slot("fake:m", model, model)], emit=emit))
    t = client.post("/tasks", json={"document_id": report["id"], "document_ids": [budget["id"]],
                                    "message": "Compare le rapport et le budget : y a-t-il des incohérences ?"}).json()
    assert t["document_ids"] == [report["id"], budget["id"]]
    done = wait(client, t["id"])
    assert done["status"] == "completed", done
    assert done["plan"]["tasks"][0]["agent"] == "cross_document"
    # the finding is visible from BOTH documents, evidence verified per document; the invented quote was refused
    fr = client.get(f"/documents/{report['id']}/findings").json()
    fb = client.get(f"/documents/{budget['id']}/findings").json()
    assert len(fr) == 1, client.get(f"/tasks/{t['id']}/events").text[-3500:]
    assert fr[0]["id"] == fb[0]["id"] and fr[0]["documents"] == [budget["id"]]
    docs_in_evidence = {e["document_id"] for e in fr[0]["evidence"]}
    assert docs_in_evidence == {report["id"], budget["id"]} and all(e["verified"] for e in fr[0]["evidence"])
    # proposal landed on the REPORT document with the right base version; bad column was rejected by the tool
    props = client.get(f"/documents/{report['id']}/proposals").json()
    assert len(props) == 1 and props[0]["operation"] == "replace_paragraph" and props[0]["base_version"] == 0
    assert "55 200" in props[0]["alternatives"][0]["content"]["text"]
    assert client.get(f"/documents/{budget['id']}/proposals").json() == []
    sse = client.get(f"/tasks/{t['id']}/events").text
    assert "compare_extracted_facts" in sse and "Unknown column" not in sse  # tool errors stay in the transcript, not the stream
    # nothing was applied in either document
    assert client.get(f"/documents/{report['id']}").json()["current_version"] == 0
    assert client.get(f"/documents/{budget['id']}").json()["current_version"] == 0


def test_cross_document_agent_is_only_eligible_with_two_documents(client, docs, monkeypatch):
    from intelligence.registry import eligible_agents
    assert "cross_document" not in {a.name for a in eligible_agents(["textual"], 1)}
    assert "cross_document" in {a.name for a in eligible_agents(["textual"], 2)}
    report, _ = docs
    plan = json.dumps({"strategy": "single_agent", "complexity": "medium", "tasks": [
        {"agent": "cross_document", "goal": "x", "document_ids": []}]})
    routes = {"main orchestrator of DocAgent": [plan], "Textual Document Agent": ['```json\n{"summary": "ok"}\n```'],
              "Independent Review Agent": ['```json\n{"verdicts": []}\n```']}
    model = RoutedChat(routes=routes)
    monkeypatch.setattr(service, "get_model_chain", lambda role, tools=None, emit=None: ModelChain([Slot("fake:m", model, model)], emit=emit))
    t = client.post("/tasks", json={"document_id": report["id"], "message": "Analyse"}).json()
    done = wait(client, t["id"])
    assert done["status"] == "completed" and done["plan"]["tasks"][0]["agent"] == "textual_document"  # guard replaced it


def test_unknown_extra_document_is_rejected(client, docs):
    r = client.post("/tasks", json={"document_id": docs[0]["id"], "document_ids": ["nope"], "message": "x"})
    assert r.status_code == 404
