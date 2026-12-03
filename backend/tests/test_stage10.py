import io
from pathlib import Path

import pymupdf
from openpyxl import load_workbook

FIX = Path(__file__).resolve().parents[2] / "fixtures"
MD = "# Rapport\n\nIntro du rapport pour le projet de jardins.\n\n## Budget\n\nLe budget total est de 12 000 euros pour 2025.\n"


def up(client, name, data):
    return client.post("/documents/upload", files={"file": (name, data)}).json()


def eid(client, doc, needle, v=None):
    q = f"?version={v}" if v is not None else ""
    return next(e["id"] for e in client.get(f"/documents/{doc['id']}/structure{q}").json()["elements"] if needle in e["content"])


def apply_edit(client, doc, element, text, base):
    p = client.post("/proposals", json={"document_id": doc["id"], "base_version": base, "operation": "replace_paragraph",
                    "target": {"element_id": element}, "alternatives": [{"content": text}]}).json()
    client.post(f"/proposals/{p['id']}/approve", json={"alternative_id": "ALT-001"})
    return client.post(f"/proposals/{p['id']}/apply", json={}).json()


def export(client, doc, fmt):
    e = client.post(f"/documents/{doc['id']}/exports", json={"format": fmt})
    assert e.status_code == 201, e.text
    return client.get(f"/exports/{e.json()['id']}/download").content


def test_pdf_export_of_a_text_document_is_readable(client):
    doc = up(client, "r.md", MD.encode())
    pdf = pymupdf.open(stream=export(client, doc, "pdf"), filetype="pdf")
    text = "".join(p.get_text() for p in pdf)
    assert "Rapport" in text and "12 000 euros" in text


def test_csv_and_xlsx_export_of_a_dataset_keep_numbers(client):
    doc = up(client, "d.csv", (FIX / "beneficiaires_sales.csv").read_bytes())
    csv_bytes = export(client, doc, "csv")
    assert csv_bytes.startswith(b"\xef\xbb\xbf") and "Léa Fournier" in csv_bytes.decode("utf-8-sig")
    wb = load_workbook(io.BytesIO(export(client, doc, "xlsx")))
    ws = wb.worksheets[0]
    assert ws["A1"].value == "id" and ws["A2"].value == 1 and ws["G2"].value == 50  # numbers are numeric cells
    assert client.post(f"/documents/{doc['id']}/exports", json={"format": "csv"}).status_code == 201
    t = up(client, "t.md", MD.encode())
    assert client.post(f"/documents/{t['id']}/exports", json={"format": "csv"}).status_code == 422  # no table


def test_restore_creates_new_version_and_never_mutates_history(client):
    doc = up(client, "r.md", MD.encode())
    intro = eid(client, doc, "Intro")
    assert apply_edit(client, doc, intro, "Nouvelle intro du rapport complète.", 0)["version"] == 1
    r = client.post(f"/documents/{doc['id']}/versions/0/restore")
    assert r.status_code == 201 and r.json() == {"document_id": doc["id"], "version": 2, "restored_from": 0}
    cur = client.get(f"/documents/{doc['id']}").json()
    assert cur["current_version"] == 2
    v2 = next(e for e in client.get(f"/documents/{doc['id']}/structure").json()["elements"] if e["id"] == intro)
    v1 = next(e for e in client.get(f"/documents/{doc['id']}/structure?version=1").json()["elements"] if e["id"] == intro)
    assert v2["content"].startswith("Intro du rapport") and v1["content"].startswith("Nouvelle intro")  # v1 untouched
    notes = [v["note"] for v in client.get(f"/documents/{doc['id']}/versions").json()]
    assert notes[0] == "Restored from v0" and len(notes) == 3
    assert client.post(f"/documents/{doc['id']}/versions/2/restore").status_code == 409  # already current
    assert client.post(f"/documents/{doc['id']}/versions/9/restore").status_code == 404
    audit = [a["action"] for a in client.get(f"/documents/{doc['id']}/audit").json()]
    assert "version_restored" in audit


def test_diff_between_versions(client):
    doc = up(client, "r.md", MD.encode())
    apply_edit(client, doc, eid(client, doc, "Intro"), "Nouvelle intro du rapport complète.", 0)
    d = client.get(f"/documents/{doc['id']}/diff", params={"a": 0, "b": 1}).json()
    assert [c["kind"] for c in d["changes"]] == ["modified"]
    assert d["changes"][0]["before"].startswith("Intro du") and d["changes"][0]["after"].startswith("Nouvelle")
    assert client.get(f"/documents/{doc['id']}/diff", params={"a": 0, "b": 0}).json()["changes"] == []


def test_manual_edit_becomes_a_new_validated_proposal(client):
    doc = up(client, "r.md", MD.encode())
    budget = eid(client, doc, "budget total")
    p = client.post("/proposals", json={"document_id": doc["id"], "base_version": 0, "operation": "replace_paragraph",
                    "target": {"element_id": budget}, "alternatives": [{"content": "Le budget est de 12 000 euros."}]}).json()
    m = client.post(f"/proposals/{p['id']}/manual-edit", json={"content": "Le budget annuel s'élève à 15 000 euros."})
    assert m.status_code == 201
    new = m.json()
    assert new["source"] == "manual" and new["status"] == "pending_review" and new["id"] != p["id"]
    assert new["validation"]["fact_preservation"] == "flagged"  # the human's invented number is flagged, not hidden
    assert client.get(f"/proposals/{p['id']}").json()["status"] == "cancelled"
    # the manual proposal still needs approval before anything changes
    assert client.get(f"/documents/{doc['id']}").json()["current_version"] == 0
    client.post(f"/proposals/{new['id']}/approve", json={"alternative_id": "ALT-001"})
    assert client.post(f"/proposals/{new['id']}/apply", json={}).status_code == 200
    assert client.post(f"/proposals/{p['id']}/manual-edit", json={"content": "x"}).status_code == 409
