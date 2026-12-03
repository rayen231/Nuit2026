import json
import time
from pathlib import Path

import pytest

from app.llm.chain import ModelChain, Slot
from app.tasks import service
from document_engine.pipeline import process
from intelligence.registry import AGENT_REGISTRY
from intelligence.tools.datasets import build_dataset_tools
from intelligence.tools.documents import ToolContext
from tests.fakes import scripted, tool_call

FIX = Path(__file__).resolve().parents[2] / "fixtures"


@pytest.fixture(scope="module")
def tools_and_table():
    _, canon = process("beneficiaires_sales.csv", (FIX / "beneficiaires_sales.csv").read_bytes())
    proposals = []
    ctx = ToolContext("d1", 0, canon, {"name": "x"}, create_proposal=lambda p: proposals.append(p) or
                      {"id": "PROP-X", "status": "pending_review", "alternatives": p["alternatives"],
                       "validation": {"fact_preservation": "not_applicable"}})
    table = next(e for e in canon.elements if e.type == "table")
    return build_dataset_tools(ctx), table.id, proposals


def call(tools, name, **kw):
    out = tools[name].invoke(kw)
    return json.loads(out) if out.startswith(("{", "[")) else out


def test_schema_and_missing(tools_and_table):
    t, eid, _ = tools_and_table
    info = call(t, "inspect_dataset", element_id=eid)
    types = {c["column"]: c["type"] for c in info["columns"]}
    assert info["n_rows"] == 21 and types["age"] == "numeric" and types["date_inscription"] == "date"
    assert types["id"] == "numeric"
    assert call(t, "detect_missing_values", element_id=eid)["missing_by_column"]["email"] == [5, 12]


def test_duplicates_exact_and_by_entity(tools_and_table):
    t, eid, _ = tools_and_table
    exact = call(t, "detect_duplicates", element_id=eid, columns=["id"])
    assert exact["duplicate_groups"][0]["rows"] == [7, 8]
    people = call(t, "detect_duplicates", element_id=eid, columns=["nom", "email"])
    rows = sorted(sorted(g["rows"]) for g in people["duplicate_groups"])
    assert rows == [[1, 15], [7, 8]]


def test_outliers_validation_and_inconsistent(tools_and_table):
    t, eid, _ = tools_and_table
    don = call(t, "detect_outliers", element_id=eid, column="montant_don")
    assert 16 in [o["row"] for o in don["outliers"]] and [o["row"] for o in don["negative"]] == [14]
    assert {r["row"] for r in call(t, "validate_column", element_id=eid, column="age", kind="age")["invalid"]} == {9, 13}
    mail = call(t, "validate_column", element_id=eid, column="email", kind="email")
    assert [r["row"] for r in mail["invalid"]] == [6]
    dates = call(t, "validate_column", element_id=eid, column="date_inscription", kind="date")
    assert dates["mixed_formats"] is True and dates["invalid"] == []
    villes = call(t, "detect_inconsistent_values", element_id=eid, column="ville")["inconsistent"]
    assert {v["canonical_suggestion"] for v in villes} == {"Lyon", "Paris"}
    q = call(t, "query_dataset", element_id=eid, column="ville", op="eq", value="lyon")
    assert q["matches"] == 6 or q["matches"] >= 5


def test_bad_inputs_return_errors_not_exceptions(tools_and_table):
    t, eid, _ = tools_and_table
    assert "Unknown column" in call(t, "inspect_column", element_id=eid, column="zzz")
    assert "not a dataset" in call(t, "inspect_dataset", element_id="e9999")


def test_propose_cell_changes_maps_columns_to_indexes(tools_and_table):
    t, eid, proposals = tools_and_table
    out = t["propose_cell_changes"].invoke({"element_id": eid, "rationale": "normaliser les villes",
        "changes": [{"row": 10, "column": "ville", "value": "Lyon"}, {"row": 11, "column": "Ville", "value": "Paris"}]})
    assert "PROP-X" in out
    assert proposals[-1]["alternatives"][0]["content"]["changes"] == [
        {"row": 10, "col": 5, "value": "Lyon"}, {"row": 11, "col": 5, "value": "Paris"}]
    assert proposals[-1]["operation"] == "change_cells"


# ---- end to end through the API with a scripted model ----
PLAN = json.dumps({"strategy": "single_agent", "complexity": "medium", "rationale": "dataset audit",
                   "tasks": [{"agent": "structured_data", "goal": "Audite et nettoie", "document_ids": []}]})


def use_script(monkeypatch, *steps):
    model = scripted(*steps)
    monkeypatch.setattr(service, "get_model_chain",
                        lambda role, tools=None, emit=None: ModelChain([Slot("fake:m", model, model)], emit=emit))


def wait(client, tid):
    for _ in range(200):
        t = client.get(f"/tasks/{tid}").json()
        if t["status"] not in ("queued", "running", "created"):
            return t
        time.sleep(0.05)
    raise AssertionError("timeout")


def test_structured_agent_end_to_end_approve_and_apply(client, monkeypatch):
    doc = client.post("/documents/upload", files={"file": ("beneficiaires_sales.csv", (FIX / "beneficiaires_sales.csv").read_bytes())}).json()
    assert doc["detected_family"] == "structured_data" and doc["page_count"] is None
    eid = next(e["id"] for e in client.get(f"/documents/{doc['id']}/structure").json()["elements"] if e["type"] == "table")
    use_script(
        monkeypatch, PLAN,
        tool_call("inspect_dataset", {"element_id": eid}, "a"),
        tool_call("report_finding", {"finding_type": "data_quality", "severity": "high",
                                     "description": "Ligne dupliquée à l'identique (id 7).",
                                     "evidence": [{"element_id": eid, "quote": "7 | Emma Leroy | emma.leroy@example.fr"}]}, "b"),
        tool_call("propose_delete_rows", {"element_id": eid, "rows": [8], "rationale": "Doublon exact de la ligne 7"}, "c"),
        tool_call("propose_cell_changes", {"element_id": eid, "rationale": "Normaliser les villes",
                  "changes": [{"row": 10, "column": "ville", "value": "Lyon"}]}, "d"),
        '{"summary": "Doublon et casse de ville détectés."}')
    t = client.post("/tasks", json={"document_id": doc["id"], "message": "Nettoie ce fichier"}).json()
    done = wait(client, t["id"])
    assert done["status"] == "completed", done
    assert done["plan"]["tasks"][0]["agent"] == "structured_data"
    props = {p["operation"]: p for p in client.get(f"/documents/{doc['id']}/proposals").json()}
    assert set(props) == {"delete_rows", "change_cells"}
    assert props["delete_rows"]["original"][0]["values"][1] == "Emma Leroy"
    # deletion is destructive: needs confirm
    d = props["delete_rows"]["id"]
    assert client.post(f"/proposals/{d}/approve", json={"alternative_id": "ALT-001"}).status_code == 400
    assert client.post(f"/proposals/{d}/approve", json={"alternative_id": "ALT-001", "confirm": True}).status_code == 200
    c = props["change_cells"]["id"]
    client.post(f"/proposals/{c}/approve", json={"alternative_id": "ALT-001"})
    r = client.post(f"/documents/{doc['id']}/proposals/apply", json={"proposal_ids": [d, c]})
    assert r.status_code == 200 and r.json()["version"] == 1
    v1 = next(e for e in client.get(f"/documents/{doc['id']}/structure").json()["elements"] if e["type"] == "table")
    assert len(v1["data"]["rows"]) == 21  # header + 20 (one duplicate removed)
    assert v1["data"]["rows"][9][5] == "Lyon"  # ville 'lyon' normalised (row 10 unchanged index before deletion)
    v0 = next(e for e in client.get(f"/documents/{doc['id']}/structure?version=0").json()["elements"] if e["type"] == "table")
    assert len(v0["data"]["rows"]) == 22 and v0["data"]["rows"][10][5] == "lyon"  # v0 untouched


def test_registry_has_structured_agent_with_dataset_allowlist():
    spec = AGENT_REGISTRY["structured_data"]
    assert spec.families == ["structured_data"] and "propose_delete_rows" in spec.tools
    assert not any(w in n for n in spec.tools for w in ("apply", "write", "overwrite"))


def test_audit_dataset_finds_every_planted_problem_in_one_call(tools_and_table):
    t, eid, _ = tools_and_table
    audit = call(t, "audit_dataset", element_id=eid)
    found = {(i["issue"], i["column"]): i["rows"] for i in audit["issues"]}
    assert found[("missing_value", "email")] == [5, 12]
    assert found[("invalid_email", "email")] == [6]
    assert found[("mixed_date_formats", "date_inscription")] == [3, 9, 19]
    assert set(found[("impossible_value", "age")]) == {9, 13}
    assert found[("negative_amount", "montant_don")] == [14]
    assert 16 in found[("extreme_outlier", "montant_don")]
    assert found[("duplicate_row", None)] == [8]
    assert found[("same_entity_different_row", None)] == [1, 15]
    assert {10, 11} <= set(found[("inconsistent_category", "ville")])
    # evidence text is directly quotable
    dup = next(i for i in audit["issues"] if i["issue"] == "duplicate_row")
    assert dup["row_text"] == "7 | Emma Leroy | emma.leroy@example.fr | 2024-05-11 | 27 | Nantes | 15"
