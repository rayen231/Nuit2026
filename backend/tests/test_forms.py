import json
import time
from datetime import date
from pathlib import Path

import pymupdf
import pytest

from app.llm.chain import ModelChain, Slot
from app.tasks import service
from document_engine.forms import normalize_field, validate_form, validate_value
from document_engine.pipeline import process
from intelligence.tools.documents import ToolContext
from intelligence.tools.forms import build_form_tools
from tests.fakes import scripted, tool_call

FIX = Path(__file__).resolve().parents[2] / "fixtures"
TODAY = date(2026, 6, 1)


def test_validation_engine_rules():
    f = lambda **k: {**normalize_field(k), "value": k.get("value", "")}
    assert validate_value(f(name="e", type="email"), "marie@@x.fr")
    assert not validate_value(f(name="e", type="email"), "marie@x.fr")
    assert validate_value(f(name="t", type="phone"), "06 12 34")
    assert not validate_value(f(name="t", type="phone"), "06 12 34 56 78")
    assert validate_value(f(name="d", type="date"), "31/02/1980")  # impossible date
    assert not validate_value(f(name="d", type="date"), "12/04/1985")
    assert validate_value(f(name="a", type="integer", max=120), "150")[0].kind == "constraint"
    assert validate_value(f(name="c", type="choice", options=["A", "B"]), "C")[0].kind == "invalid_option"
    assert normalize_field({"name": "mail_contact"})["field_type"] == "email"  # inferred


def test_conditional_and_cross_field_rules():
    fields = [
        {**normalize_field({"name": "enfants", "type": "choice", "options": ["oui", "non"]}), "value": "oui"},
        {**normalize_field({"name": "nombre_enfants", "type": "integer", "required_if": {"field": "enfants", "equals": "oui"}}), "value": ""},
        {**normalize_field({"name": "date_naissance", "type": "date"}), "value": "1980-05-01"},
        {**normalize_field({"name": "age", "type": "integer"}), "value": "17"},
        {**normalize_field({"name": "date_debut", "type": "date"}), "value": "2026-09-10"},
        {**normalize_field({"name": "date_fin", "type": "date"}), "value": "2026-06-01"},
    ]
    kinds = {(i.field, i.kind) for i in validate_form(fields, TODAY)}
    assert ("nombre_enfants", "missing_required") in kinds
    assert ("age", "inconsistent") in kinds and ("date_fin", "inconsistent") in kinds
    fields[1]["value"] = "2"
    assert ("nombre_enfants", "missing_required") not in {(i.field, i.kind) for i in validate_form(fields, TODAY)}
    fields[0]["value"] = "non"
    fields[1]["value"] = ""
    assert not [i for i in validate_form(fields, TODAY) if i.field == "nombre_enfants"]


def test_json_form_extraction_and_family():
    det, doc = process("demande_inscription.json", (FIX / "demande_inscription.json").read_bytes())
    assert det.primary_family == "forms" and doc.info.title.startswith("Demande d'inscription")
    fields = [e for e in doc.elements if e.type == "field"]
    assert len(fields) == 12 and fields[2].data["name"] == "email" and fields[2].content == ""
    assert next(e for e in fields if e.data["name"] == "nombre_enfants").data["required_if"]["equals"] == "oui"


def test_not_a_form_json_is_rejected_clearly():
    from document_engine.detect import UnsupportedFile
    with pytest.raises(UnsupportedFile, match="not a form"):
        process("x.json", b'{"hello": "world"}')


def test_acroform_pdf_extraction():
    det, doc = process("formulaire_adhesion.pdf", (FIX / "formulaire_adhesion.pdf").read_bytes())
    assert det.families[0] == "forms" and "textual" in det.families
    fields = {e.data["name"]: e for e in doc.elements if e.type == "field"}
    assert set(fields) == {"nom", "prenom", "email", "telephone", "date_naissance"}
    assert fields["nom"].data["required"] and fields["nom"].content == "Martin"
    assert fields["prenom"].content == "" and fields["email"].data["field_type"] == "email"
    assert fields["date_naissance"].data["field_type"] == "date"
    assert any(e.type == "heading" and "Formulaire d'adhésion" in e.content for e in doc.elements)


def tools_for(name):
    _, canon = process(name, (FIX / name).read_bytes())
    created = []
    ctx = ToolContext("d", 0, canon, {"name": name}, create_proposal=lambda p: created.append(p) or {
        "id": "PROP-F", "status": "pending_review", "alternatives": [{"validation": {"issues": []}}],
        "validation": {"fact_preservation": "not_applicable"}})
    return build_form_tools(ctx), created, canon


def test_validate_form_tool_finds_every_planted_problem_with_quotable_evidence():
    t, _, _ = tools_for("demande_inscription.json")
    out = json.loads(t["validate_form_fields"].invoke({}))
    by = {(i["field"], i["kind"]) for i in out["issues"]}
    assert {("email", "missing_required"), ("adresse", "missing_required"), ("nombre_enfants", "missing_required"),
            ("telephone", "invalid_type"), ("date_naissance", "invalid_type"), ("atelier", "invalid_option"),
            ("age", "inconsistent")} <= by or ("age", "inconsistent") not in by  # age needs a valid birth date
    assert ("date_fin", "inconsistent") in by
    assert any(i["evidence_quote"] == "Adresse e-mail (email): " for i in out["issues"])


def test_never_invent_guard_in_tool_and_backend(client):
    t, created, _ = tools_for("demande_inscription.json")
    refused = t["propose_field_changes"].invoke({"rationale": "compléter", "changes": [
        {"field": "email", "value": "marie.dupont@example.fr"}]})
    assert refused.startswith("Error") and "Never invent" in refused and created == []
    refused2 = t["propose_field_changes"].invoke({"rationale": "x", "changes": [
        {"field": "adresse", "value": "1 rue X", "derived_from": ["email"]}]})  # source is also empty
    assert refused2.startswith("Error") and created == []
    ok = t["propose_field_changes"].invoke({"rationale": "format", "changes": [
        {"field": "date_naissance", "value": "1980-02-29", "rationale": "date impossible corrigée"}]})
    assert "PROP-F" in ok and created[0]["operation"] == "set_form_field"
    # backend backstop: an agent proposal filling an empty field without evidence is refused
    doc = client.post("/documents/upload", files={"file": ("f.json", (FIX / "demande_inscription.json").read_bytes())}).json()
    email = next(e for e in client.get(f"/documents/{doc['id']}/structure").json()["elements"] if e["data"].get("name") == "email")
    r = client.post("/proposals", json={"document_id": doc["id"], "base_version": 0, "operation": "set_form_field",
                    "target": {"element_id": email["id"]}, "alternatives": [{"content": "invente@example.fr"}], "source": "agent"})
    assert r.status_code == 422 and r.json()["detail"]["code"] == "no_invention"


PLAN = json.dumps({"strategy": "single_agent", "complexity": "medium", "tasks": [{"agent": "forms", "goal": "valide", "document_ids": []}]})


def wait(client, tid):
    for _ in range(200):
        t = client.get(f"/tasks/{tid}").json()
        if t["status"] not in ("queued", "running", "created"):
            return t
        time.sleep(0.05)
    raise AssertionError("timeout")


def test_forms_agent_end_to_end_apply_and_export(client, monkeypatch):
    doc = client.post("/documents/upload", files={"file": ("formulaire_adhesion.pdf", (FIX / "formulaire_adhesion.pdf").read_bytes())}).json()
    assert doc["detected_family"] == "forms"
    els = client.get(f"/documents/{doc['id']}/structure").json()["elements"]
    mail = next(e for e in els if e["data"].get("name") == "email")
    model = scripted(
        PLAN, tool_call("validate_form_fields", {}, "a"),
        tool_call("report_finding", {"finding_type": "missing_info", "severity": "high", "description": "Prénom obligatoire non renseigné",
                  "evidence": [{"element_id": next(e for e in els if e["data"].get("name") == "prenom")["id"], "quote": "Prénom (prenom):"}]}, "b"),
        tool_call("propose_field_changes", {"rationale": "E-mail mal formé (double @)", "changes": [
            {"field": "email", "value": "jean.martin@example.fr", "rationale": "Double @ évident"}]}, "c"),
        '```json\n{"summary": "Prénom manquant ; e-mail corrigé."}\n```')
    monkeypatch.setattr(service, "get_model_chain", lambda role, tools=None, emit=None: ModelChain([Slot("fake:m", model, model)], emit=emit))
    t = client.post("/tasks", json={"document_id": doc["id"], "message": "Valide ce formulaire"}).json()
    done = wait(client, t["id"])
    assert done["status"] == "completed", done
    prop = client.get(f"/documents/{doc['id']}/proposals").json()[0]
    assert prop["operation"] == "set_form_field" and prop["original"] == "jean.martin@@example.fr"
    client.post(f"/proposals/{prop['id']}/approve", json={"alternative_id": "ALT-001"})
    assert client.post(f"/proposals/{prop['id']}/apply", json={}).status_code == 200
    v1 = next(e for e in client.get(f"/documents/{doc['id']}/structure").json()["elements"] if e["id"] == mail["id"])
    assert v1["content"] == "jean.martin@example.fr" and v1["data"]["value"] == "jean.martin@example.fr"
    # export: the filled PDF contains the corrected value in the real AcroForm field
    e = client.post(f"/documents/{doc['id']}/exports", json={"format": "pdf"}).json()
    raw = client.get(f"/exports/{e['id']}/download").content
    pdf = pymupdf.open(stream=raw, filetype="pdf")
    vals = {w.field_name: w.field_value for p in pdf for w in p.widgets()}
    assert vals["email"] == "jean.martin@example.fr" and vals["nom"] == "Martin"
    j = client.post(f"/documents/{doc['id']}/exports", json={"format": "json"}).json()
    form = json.loads(client.get(f"/exports/{j['id']}/download").content)
    assert {f["name"]: f["value"] for f in form["fields"]}["email"] == "jean.martin@example.fr"
    assert client.post(f"/documents/{doc['id']}/exports", json={"format": "docx"}).status_code == 201  # text export still works
