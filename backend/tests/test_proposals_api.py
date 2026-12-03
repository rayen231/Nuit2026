"""Invariant tests (PLAN section 3): approval required, stale base rejected, one-time approval,
append-only audit, destructive confirmation, immutability."""
import sqlite3

import pytest

from app import db

MD = ("# Rapport\n\nIntro du rapport pour le projet de jardins.\n\n## Budget\n\n"
      "Le budget total est de 12 000 euros pour 2025.\n\n## Fin\n\nMerci à tous.\n")


@pytest.fixture
def doc(client):
    return client.post("/documents/upload", files={"file": ("r.md", MD.encode())}).json()


def structure(client, doc, version=None):
    q = f"?version={version}" if version is not None else ""
    return client.get(f"/documents/{doc['id']}/structure{q}").json()


def eid(client, doc, text, version=None):
    return next(e["id"] for e in structure(client, doc, version)["elements"] if text in e["content"])


def propose(client, doc, element, text, base=0, **kw):
    body = {
        "document_id": doc["id"], "base_version": base, "operation": "replace_paragraph",
        "target": {"element_id": element},
        "alternatives": [{"content": text, "explanation": "clarté"}, {"content": text + " !"}],
        "rationale": "test", **kw,
    }
    return client.post("/proposals", json=body)


def full_flow(client, pid, alt="ALT-001"):
    assert client.post(f"/proposals/{pid}/approve", json={"alternative_id": alt}).status_code == 200
    return client.post(f"/proposals/{pid}/apply", json={})


def test_original_is_filled_server_side_and_facts_checked(client, doc):
    e = eid(client, doc, "budget total")
    p = propose(client, doc, e, "Le budget est de 15 000 euros.").json()
    assert p["original"] == "Le budget total est de 12 000 euros pour 2025."
    assert p["status"] == "pending_review"
    v = p["validation"]
    assert v["fact_preservation"] == "flagged" and any("12000" in i for i in v["issues"])
    assert len(p["alternatives"]) == 2 and p["recommended_alternative"] == "ALT-001"


def test_agent_cannot_change_document_without_approval(client, doc):
    e = eid(client, doc, "Intro")
    p = propose(client, doc, e, "Nouvelle intro du rapport.").json()
    # not approved -> apply refused, document untouched
    r = client.post(f"/proposals/{p['id']}/apply", json={})
    assert r.status_code == 409 and r.json()["detail"]["code"] == "not_approved"
    assert client.get(f"/documents/{doc['id']}").json()["current_version"] == 0


def test_approve_apply_creates_new_immutable_version(client, doc):
    e = eid(client, doc, "Intro")
    p = propose(client, doc, e, "Nouvelle intro du rapport.").json()
    r = full_flow(client, p["id"])
    assert r.status_code == 200 and r.json()["version"] == 1
    v0 = structure(client, doc, 0)["elements"]
    v1 = structure(client, doc, 1)["elements"]
    assert next(x for x in v0 if x["id"] == e)["content"].startswith("Intro du rapport")
    assert next(x for x in v1 if x["id"] == e)["content"] == "Nouvelle intro du rapport."
    assert [v["version_number"] for v in client.get(f"/documents/{doc['id']}/versions").json()] == [1, 0]
    assert client.get(f"/proposals/{p['id']}").json()["status"] == "applied"


def test_approval_is_consumed_once_and_idempotency_key(client, doc):
    e = eid(client, doc, "Intro")
    p = propose(client, doc, e, "Intro numéro deux du rapport.").json()
    client.post(f"/proposals/{p['id']}/approve", json={"alternative_id": "ALT-001"})
    h = {"Idempotency-Key": "k1"}
    first = client.post(f"/proposals/{p['id']}/apply", json={}, headers=h).json()
    replay = client.post(f"/proposals/{p['id']}/apply", json={}, headers=h)
    assert replay.status_code == 200 and replay.json() == first  # idempotent replay
    again = client.post(f"/proposals/{p['id']}/apply", json={})
    assert again.status_code == 409 and again.json()["detail"]["code"] == "not_approved"
    assert client.get(f"/documents/{doc['id']}").json()["current_version"] == 1


def test_stale_base_version_rejected_then_explicit_rebase(client, doc):
    a = propose(client, doc, eid(client, doc, "Intro"), "Intro A du rapport.").json()
    b = propose(client, doc, eid(client, doc, "Merci"), "Merci beaucoup à tous.").json()
    assert full_flow(client, a["id"]).status_code == 200  # doc now at v1
    client.post(f"/proposals/{b['id']}/approve", json={"alternative_id": "ALT-001"})
    stale = client.post(f"/proposals/{b['id']}/apply", json={})
    assert stale.status_code == 409 and stale.json()["detail"]["code"] == "stale_base_version"
    assert client.get(f"/proposals/{b['id']}").json()["stale"] is True
    ok = client.post(f"/proposals/{b['id']}/apply", json={"rebase": True})
    assert ok.status_code == 200 and ok.json()["version"] == 2
    final = structure(client, doc)["elements"]
    assert any(x["content"] == "Intro A du rapport." for x in final)
    assert any(x["content"] == "Merci beaucoup à tous." for x in final)


def test_rebase_refuses_when_target_changed(client, doc):
    e = eid(client, doc, "Intro")
    a = propose(client, doc, e, "Intro A du rapport.").json()
    b = propose(client, doc, e, "Intro B du rapport.").json()
    assert full_flow(client, a["id"]).status_code == 200
    client.post(f"/proposals/{b['id']}/approve", json={"alternative_id": "ALT-001"})
    r = client.post(f"/proposals/{b['id']}/apply", json={"rebase": True})
    assert r.status_code == 409 and r.json()["detail"]["code"] == "target_changed"
    assert client.get(f"/proposals/{b['id']}").json()["status"] == "failed"


def test_batch_accept_all_makes_one_version_and_detects_conflicts(client, doc):
    a = propose(client, doc, eid(client, doc, "Intro"), "Intro A du rapport.").json()
    b = propose(client, doc, eid(client, doc, "Merci"), "Merci à toutes et tous.").json()
    for p in (a, b):
        client.post(f"/proposals/{p['id']}/approve", json={"alternative_id": "ALT-001"})
    r = client.post(f"/documents/{doc['id']}/proposals/apply", json={"proposal_ids": [a["id"], b["id"]]})
    assert r.status_code == 200 and r.json()["version"] == 1
    c1 = propose(client, doc, eid(client, doc, "Intro", 1), "Intro C.", base=1).json()
    c2 = propose(client, doc, eid(client, doc, "Intro", 1), "Intro D.", base=1).json()
    for p in (c1, c2):
        client.post(f"/proposals/{p['id']}/approve", json={"alternative_id": "ALT-001"})
    bad = client.post(f"/documents/{doc['id']}/proposals/apply", json={"proposal_ids": [c1["id"], c2["id"]]})
    assert bad.status_code == 409 and bad.json()["detail"]["code"] == "conflicting_targets"
    assert client.get(f"/documents/{doc['id']}").json()["current_version"] == 1


def test_reject_and_bad_alternative_and_wrong_status(client, doc):
    p = propose(client, doc, eid(client, doc, "Intro"), "Intro X du rapport.").json()
    assert client.post(f"/proposals/{p['id']}/approve", json={"alternative_id": "ALT-099"}).status_code == 422
    assert client.post(f"/proposals/{p['id']}/reject", json={"reason": "non"}).json()["status"] == "rejected"
    assert client.post(f"/proposals/{p['id']}/approve", json={"alternative_id": "ALT-001"}).status_code == 409


def test_delete_section_needs_explicit_confirmation(client, doc):
    h = eid(client, doc, "Fin")
    body = {"document_id": doc["id"], "base_version": 0, "operation": "delete_section",
            "target": {"element_id": h}, "alternatives": [{"content": {}}], "rationale": "inutile"}
    p = client.post("/proposals", json=body).json()
    no = client.post(f"/proposals/{p['id']}/approve", json={"alternative_id": "ALT-001"})
    assert no.status_code == 400 and no.json()["detail"]["code"] == "confirmation_required"
    yes = client.post(f"/proposals/{p['id']}/approve", json={"alternative_id": "ALT-001", "confirm": True})
    assert yes.status_code == 200
    assert client.post(f"/proposals/{p['id']}/apply", json={}).status_code == 200
    assert not any(e["content"] == "Fin" for e in structure(client, doc)["elements"])


def test_invalid_proposals_are_rejected(client, doc):
    bad_target = propose(client, doc, "e9999", "x")
    assert bad_target.status_code == 422 and bad_target.json()["detail"]["code"] == "target_missing"
    bad_op = client.post("/proposals", json={
        "document_id": doc["id"], "base_version": 0, "operation": "overwrite_file",
        "target": {}, "alternatives": [{"content": "x"}]})
    assert bad_op.status_code == 422
    bad_content = client.post("/proposals", json={
        "document_id": doc["id"], "base_version": 0, "operation": "insert_section",
        "target": {}, "alternatives": [{"content": {"paragraphs": ["x"]}}]})
    assert bad_content.status_code == 422
    assert client.get(f"/documents/{doc['id']}").json()["current_version"] == 0


def test_audit_log_records_and_is_append_only(client, doc):
    p = propose(client, doc, eid(client, doc, "Intro"), "Intro Z du rapport.").json()
    full_flow(client, p["id"])
    actions = [a["action"] for a in client.get(f"/documents/{doc['id']}/audit").json()]
    assert {"document_uploaded", "proposal_created", "proposal_approved", "proposal_applied"} <= set(actions)
    conn = sqlite3.connect(db.db_path())
    with pytest.raises(sqlite3.DatabaseError):
        conn.execute("DELETE FROM audit_log")
    with pytest.raises(sqlite3.DatabaseError):
        conn.execute("UPDATE audit_log SET action='x'")
    conn.close()
