"""Stage 3b end to end with scripted models: plan -> agent tools -> findings/proposals -> events."""
import json
import time
from pathlib import Path

import pytest
from langchain_core.messages import AIMessage

from app.llm.chain import ModelChain, Slot
from app.tasks import service
from intelligence.registry import AGENT_REGISTRY
from tests.fakes import scripted, tool_call

FIX = Path(__file__).resolve().parents[2] / "fixtures"
PLAN_SINGLE = json.dumps({"strategy": "single_agent", "complexity": "medium", "rationale": "review",
                          "tasks": [{"agent": "textual_document", "goal": "Analyse le rapport", "document_ids": []}]})


@pytest.fixture
def doc(client):
    return client.post("/documents/upload", files={"file": ("rapport_projet.md", (FIX / "rapport_projet.md").read_bytes())}).json()


def use_script(monkeypatch, *steps):
    model = scripted(*steps)

    def factory(role, tools=None, emit=None):
        return ModelChain([Slot("fake:model", model, model)], emit=emit)

    monkeypatch.setattr(service, "get_model_chain", factory)
    return model


def wait(client, tid, timeout=10):
    end = time.time() + timeout
    while time.time() < end:
        t = client.get(f"/tasks/{tid}").json()
        if t["status"] not in ("queued", "running", "created"):
            return t
        time.sleep(0.05)
    raise AssertionError("task did not finish")


def element(client, doc, needle):
    s = client.get(f"/documents/{doc['id']}/structure").json()
    return next(e for e in s["elements"] if needle in e["content"])


def test_single_agent_flow_creates_finding_and_proposal_never_modifies(client, doc, monkeypatch):
    e_intro = element(client, doc, "créée le 12 mars 2019")
    e_hist = element(client, doc, "fondation en 2018")
    use_script(
        monkeypatch,
        PLAN_SINGLE,
        tool_call("get_document_info", {}, "a"),
        tool_call("report_finding", {
            "finding_type": "contradiction", "severity": "high",
            "description": "Date de création contradictoire (2019 vs 2018).",
            "evidence": [{"element_id": e_intro["id"], "quote": "créée le 12 mars 2019"},
                         {"element_id": e_hist["id"], "quote": "fondation en 2018"}]}, "b"),
        tool_call("propose_replace_paragraph", {
            "element_id": e_hist["id"], "rationale": "Aligner la date de fondation.",
            "alternatives": [e_hist["content"].replace("2018", "2019"),
                             e_hist["content"].replace("en 2018", "le 12 mars 2019")]}, "c"),
        '{"summary": "Contradiction de date trouvée ; correction proposée.", "open_questions": []}',
    )
    t = client.post("/tasks", json={"document_id": doc["id"], "message": "Analyse ce rapport"}).json()
    done = wait(client, t["id"])
    assert done["status"] == "completed", done
    assert "Contradiction de date" in done["output"]["answer"]
    assert done["plan"]["strategy"] == "single_agent"
    assert len(done["output"]["finding_ids"]) == 1 and len(done["output"]["proposal_ids"]) == 1

    # invariant: agents only propose. Document untouched, proposal pending a human decision.
    assert client.get(f"/documents/{doc['id']}").json()["current_version"] == 0
    p = client.get(f"/proposals/{done['output']['proposal_ids'][0]}").json()
    assert p["status"] == "pending_review" and len(p["alternatives"]) == 2
    assert p["original"] == e_hist["content"] and p["task_id"] != t["id"]  # child agent task
    f = client.get(f"/documents/{doc['id']}/findings").json()[0]
    assert f["severity"] == "high" and all(ev["verified"] for ev in f["evidence"])

    # child agent task recorded; events persisted with increasing seq and replayable via SSE
    kids = client.get(f"/tasks/{t['id']}/agents").json()
    assert [k["agent"] for k in kids] == ["textual_document"] and kids[0]["status"] == "completed"
    sse = client.get(f"/tasks/{t['id']}/events").text
    names = [ln.removeprefix("event: ") for ln in sse.splitlines() if ln.startswith("event: ")]
    for expected in ["task_started", "plan_created", "agent_started", "tool_called", "finding_created",
                     "proposal_created", "agent_completed", "task_completed"]:
        assert expected in names, (expected, names)
    assert names.index("plan_created") < names.index("agent_started") < names.index("task_completed")
    ids = [int(ln.removeprefix("id: ")) for ln in sse.splitlines() if ln.startswith("id: ")]
    assert ids == sorted(ids) and len(set(ids)) == len(ids)
    # resume: Last-Event-ID replays only what came after
    tail = client.get(f"/tasks/{t['id']}/events", headers={"Last-Event-ID": str(ids[-2])}).text
    assert tail.count("event: ") == 1 and "task_completed" in tail
    # chat memory recorded
    chat = client.get(f"/documents/{doc['id']}/chat").json()
    assert [m["role"] for m in chat] == ["user", "assistant"]


def test_fabricated_evidence_is_rejected_agent_can_recover(client, doc, monkeypatch):
    e = element(client, doc, "budget total")
    use_script(
        monkeypatch, PLAN_SINGLE,
        tool_call("report_finding", {"finding_type": "contradiction", "severity": "high",
                                     "description": "Montant inventé",
                                     "evidence": [{"element_id": e["id"], "quote": "un total de 99 999 euros"}]}, "a"),
        tool_call("report_finding", {"finding_type": "contradiction", "severity": "medium",
                                     "description": "Le budget annoncé est à vérifier",
                                     "evidence": [{"element_id": e["id"], "quote": "48 000 euros"}]}, "b"),
        '{"summary": "ok"}')
    t = client.post("/tasks", json={"document_id": doc["id"], "message": "Vérifie le budget"}).json()
    done = wait(client, t["id"])
    assert done["status"] == "completed" and len(done["output"]["finding_ids"]) == 1
    assert client.get(f"/documents/{doc['id']}/findings").json()[0]["description"].startswith("Le budget annoncé")


def test_trivial_request_never_spawns_subagent(client, doc, monkeypatch):
    use_script(monkeypatch, PLAN_SINGLE,  # planner over-delegates...
               tool_call("get_document_info", {}, "a"), "Le document compte 1 page.")
    t = client.post("/tasks", json={"document_id": doc["id"], "message": "Combien de pages fait ce document ?"}).json()
    done = wait(client, t["id"])
    assert done["plan"]["strategy"] == "direct"  # ...guardrail forces direct
    assert client.get(f"/tasks/{t['id']}/agents").json() == []
    assert "1 page" in done["output"]["answer"]


def test_invalid_planner_output_falls_back_to_deterministic_plan(client, doc, monkeypatch):
    use_script(monkeypatch, "pas du json", "toujours pas du json",
               '{"summary": "Analyse faite."}')
    t = client.post("/tasks", json={"document_id": doc["id"], "message": "Relis ce document"}).json()
    done = wait(client, t["id"])
    assert done["status"] == "completed" and done["plan"]["rationale"] == "fallback plan"
    assert done["plan"]["tasks"][0]["agent"] == "textual_document"


def test_session_busy_idempotency_and_cancel(client, doc, monkeypatch):
    def slow(_):
        time.sleep(0.8)
        return AIMessage(content=PLAN_SINGLE)

    use_script(monkeypatch, slow, '{"summary": "x"}')
    h = {"Idempotency-Key": "abc"}
    t = client.post("/tasks", json={"document_id": doc["id"], "message": "Analyse"}, headers=h).json()
    again = client.post("/tasks", json={"document_id": doc["id"], "message": "Analyse"}, headers=h)
    assert again.json()["id"] == t["id"]  # idempotent replay
    busy = client.post("/tasks", json={"document_id": doc["id"], "message": "Autre chose"})
    assert busy.status_code == 409 and busy.json()["detail"]["code"] == "session_busy"
    assert client.post("/tasks", json={"document_id": doc["id"], "message": "Autre"}, headers=h).status_code == 409
    client.post(f"/tasks/{t['id']}/cancel")
    done = wait(client, t["id"])
    assert done["status"] == "cancelled"
    sse = client.get(f"/tasks/{t['id']}/events").text
    assert "task_cancelled" in sse
    nxt = client.post("/tasks", json={"document_id": doc["id"], "message": "Nouvelle demande"})
    assert nxt.status_code == 202  # lease released after cancel
    client.post(f"/tasks/{nxt.json()['id']}/cancel")


def test_agents_have_no_write_capability_by_construction(client, doc):
    from app.documents import service as docs
    from intelligence.orchestrator import Deps, DocBundle, Orchestrator
    version, canon = docs.load_version(doc["id"])
    deps = Deps(load_doc=lambda i: DocBundle(i, version, canon, doc), create_proposal=lambda p: {},
                create_finding=lambda *a: {}, chain_factory=lambda *a: None, emit=lambda *a: None)
    orch = Orchestrator(deps)
    forbidden = ("apply", "write", "overwrite", "save", "delete_document", "approve", "execute")
    for spec in AGENT_REGISTRY.values():
        tools, _ = orch._tools_for(spec, DocBundle(doc["id"], version, canon, doc), None)
        for t in tools:
            assert not any(w in t.name for w in forbidden), t.name
        assert {t.name for t in tools} <= set(spec.tools) | {"list_skills", "view_skill"}


def test_recovery_marks_stale_running_tasks_failed(client, doc):
    from app import db
    with db.write() as conn:
        conn.execute("INSERT INTO tasks (id, kind, session_id, document_ids, input, status, created_at)"
                     " VALUES ('T-OLD','chat',?,?, 'x','running','2025-01-01')", (doc["id"], json.dumps([doc["id"]])))
    assert service.recover_after_restart() == 1
    assert client.get("/tasks/T-OLD").json()["status"] == "failed"
