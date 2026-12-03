import io

from docx import Document

MD = "# Rapport annuel\n\nCe document présente le bilan de l'année écoulée en détail.\n\n## Budget\n\nLe budget total est de 12 000 euros.\n"


def upload(client, name="rapport.md", data=None):
    data = MD.encode() if data is None else data
    return client.post("/documents/upload", files={"file": (name, data)})


def test_upload_creates_version_zero_and_keeps_original(client, tmp_path):
    r = upload(client)
    assert r.status_code == 201
    doc = r.json()
    assert doc["detected_family"] == "textual" and doc["source_format"] == "markdown"
    assert doc["language"] == "fr" and doc["current_version"] == 0
    original = tmp_path / "data" / doc["original_key"]
    assert original.read_bytes() == MD.encode()  # untouched


def test_structure_and_versions(client):
    doc = upload(client).json()
    s = client.get(f"/documents/{doc['id']}/structure").json()
    assert s["version"] == 0
    assert [o["title"] for o in s["outline"]] == ["Rapport annuel", "Budget"]
    assert s["elements"][0]["id"] == "e0001"
    assert s["elements"][3]["parent_id"] == "e0003"
    v = client.get(f"/documents/{doc['id']}/versions").json()
    assert len(v) == 1 and v[0]["version_number"] == 0 and len(v[0]["checksum"]) == 64
    assert client.get(f"/documents/{doc['id']}/structure?version=5").status_code == 404


def test_list_and_get(client):
    upload(client)
    docs = client.get("/documents").json()
    assert len(docs) == 1
    assert client.get(f"/documents/{docs[0]['id']}").json()["name"] == "rapport.md"
    assert client.get("/documents/does-not-exist").status_code == 404


def test_docx_upload(client):
    buf = io.BytesIO()
    d = Document()
    d.add_heading("Titre", 1)
    d.add_paragraph("Un paragraphe de test suffisamment long pour la détection de langue.")
    d.save(buf)
    r = upload(client, "x.docx", buf.getvalue())
    assert r.status_code == 201 and r.json()["source_format"] == "docx"


def test_rejections(client):
    assert upload(client, "e.txt", b"").status_code == 422
    assert upload(client, "img.png", b"\x89PNG\r\n\x1a\n" + b"0" * 40).status_code == 415  # visual: later stage
    assert upload(client, "b.bin", b"\x00\x01" * 200).status_code == 422
    assert upload(client, "../../evil.md", MD.encode()).json()["name"] == "evil.md"
