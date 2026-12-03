import io

import pytest
from docx import Document
from langchain_core.messages import AIMessage

from app.llm.chain import ModelChain, Slot
from app.proposals import regenerate as regen
from tests.fakes import scripted

MD = "# Rapport\n\nIntro du rapport pour le projet.\n\n- Point un\n- Point deux\n\n## Budget\n\nLe budget est de 12 000 euros.\n"


@pytest.fixture
def doc(client):
    return client.post("/documents/upload", files={"file": ("r.md", MD.encode())}).json()


def test_version_detail_and_exports(client, doc):
    v = client.get(f"/documents/{doc['id']}/versions/0").json()
    assert v["version_number"] == 0 and len(v["elements"]) == 6
    e = client.post(f"/documents/{doc['id']}/exports", json={"format": "md"}).json()
    body = client.get(f"/exports/{e['id']}/download")
    assert body.status_code == 200 and "# Rapport" in body.text and "- Point un" in body.text
    d = client.post(f"/documents/{doc['id']}/exports", json={"format": "docx"}).json()
    raw = client.get(f"/exports/{d['id']}/download").content
    paras = [p.text for p in Document(io.BytesIO(raw)).paragraphs]
    assert "Le budget est de 12 000 euros." in paras and d["filename"] == "r_v0.docx"
    assert client.post(f"/documents/{doc['id']}/exports", json={"format": "xyz"}).status_code == 422
    assert len(client.get(f"/documents/{doc['id']}/exports").json()) == 2


async def test_regenerate_adds_validated_alternatives(client, doc):
    el = next(e for e in client.get(f"/documents/{doc['id']}/structure").json()["elements"] if "budget est" in e["content"])
    p = client.post("/proposals", json={
        "document_id": doc["id"], "base_version": 0, "operation": "replace_paragraph",
        "target": {"element_id": el["id"]}, "alternatives": [{"content": "Le budget s'élève à 12 000 euros."}]}).json()
    model = scripted(AIMessage(content='{"alternatives": [{"text": "Le budget prévu est de 12 000 euros.", "explanation": "plus formel"},'
                                       '{"text": "Budget : 15 000 euros.", "explanation": "oups"}]}'))
    chain = ModelChain([Slot("f:m", model, model)])
    out = await regen.regenerate(p["id"], "plus formel", chain_factory=lambda *a: chain)
    assert [a["id"] for a in out["alternatives"]] == ["ALT-001", "ALT-002", "ALT-003"]
    assert out["alternatives"][1]["validation"]["fact_preservation"] == "passed"
    assert out["alternatives"][2]["validation"]["fact_preservation"] == "flagged"  # invented number caught
    assert out["status"] == "pending_review"
