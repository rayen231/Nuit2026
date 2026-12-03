"""Stage 8: images, scans, embedded images, OCR confidence flags, attachments (fake vision)."""
import json
import time
from pathlib import Path

import pytest

from app import vision as vision_mod
from app.llm.chain import ModelChain, Slot
from app.tasks import service
from document_engine.enrich import enrich_with_vision
from document_engine.pipeline import process
from document_engine.vision import ImageAnalysis, Region, TableRegion, parse_analysis
from tests.fakes import RoutedChat, tool_call

FIX = Path(__file__).resolve().parents[2] / "fixtures"

RECU = ImageAnalysis(
    kind="scan_page", language="fr",
    description="Reçu de don de l'association Les Jardins Partagés pour 150 euros, avec un tableau de paiements.",
    regions=[Region(type="heading", text="REÇU DE DON", confidence=0.98),
             Region(type="paragraph", text="Nous certifions avoir reçu de Madame Marie Dupont la somme de 150 euros.", confidence=0.95),
             Region(type="paragraph", text="n° de reçu 2025-0317", confidence=0.41)],
    tables=[TableRegion(rows=[["Date", "Montant", "Mode"], ["14/03/2025", "150,00", "Chèque"], ["02/05/2025", "40,00", "Virement"]], confidence=0.9)],
    unreadable=["pied de page très petit"])
CHART = ImageAnalysis(kind="chart", description="Diagramme en barres : participants par atelier (Jardinage 70, Compostage 65, Cuisine 40, Poterie 25).")


async def fake_analyzer(raw, mime, hint):
    return CHART if "chart" in hint or "embedded" in hint else RECU


def test_image_and_scan_extraction_placeholders():
    det, doc = process("scan_recu_don.png", (FIX / "scan_recu_don.png").read_bytes())
    assert det.primary_family == "visual" and doc.info.source_format == "image"
    img = next(e for e in doc.elements if e.type == "image")
    assert img.data["pending_analysis"] and doc._assets[img.id].startswith(b"\x89PNG")
    det, doc = process("scan_recu_don.pdf", (FIX / "scan_recu_don.pdf").read_bytes())
    assert det.families == ["visual"] and "scanned" in det.flags
    page = next(e for e in doc.elements if e.type == "image")
    assert page.data["kind"] == "scan_page" and page.source.page == 1 and page.id in doc._assets


@pytest.mark.parametrize("name", ["bilan_ateliers.docx", "bilan_ateliers.pdf"])
def test_embedded_images_found_in_born_digital_documents(name):
    det, doc = process(name, (FIX / name).read_bytes())
    assert det.primary_family == "textual"
    kinds = [e.type for e in doc.elements]
    assert "image" in kinds and doc.info.flags.count("has_images") == 1
    img = next(e for e in doc.elements if e.type == "image")
    assert img.data["kind"] == "embedded_image" and doc._assets[img.id]
    # the image sits between the paragraphs it illustrates (reading order)
    i = kinds.index("image")
    assert doc.elements[i - 1].type == "paragraph" and doc.elements[i + 1].type == "paragraph"


async def test_enrichment_creates_ocr_elements_with_confidence_flags():
    _, doc = process("scan_recu_don.png", (FIX / "scan_recu_don.png").read_bytes())
    assert await enrich_with_vision(doc, fake_analyzer) == 1
    img = next(e for e in doc.elements if e.type == "image")
    assert img.content.startswith("Reçu de don") and img.data["needs_review"] and img.data["unreadable"]
    ocr = [e for e in doc.elements if e.metadata.get("source") == "ocr"]
    assert [e.type for e in ocr] == ["heading", "paragraph", "paragraph", "table"]
    assert [e.metadata["needs_review"] for e in ocr] == [False, False, True, False]  # 0.41 -> human check
    assert ocr[3].data["rows"][1] == ["14/03/2025", "150,00", "Chèque"]
    assert doc.info.language == "fr"
    # OCR elements follow the image in reading order, ids unique and stable
    order = [e.id for e in doc.elements]
    assert order.index(ocr[0].id) == order.index(img.id) + 1 and len(set(order)) == len(order)


async def test_vision_failure_is_flagged_not_fatal():
    async def down(*a):
        raise RuntimeError("503 vision unavailable")

    _, doc = process("scan_recu_don.png", (FIX / "scan_recu_don.png").read_bytes())
    await enrich_with_vision(doc, down)
    img = next(e for e in doc.elements if e.type == "image")
    assert img.data["needs_review"] and "indisponible" in img.content and not img.data["pending_analysis"]


def test_parse_analysis_is_tolerant_about_confidence_scale_and_fences():
    a = parse_analysis('```json\n{"kind": "weird", "description": "x", "regions": [{"text": "a", "confidence": 95}]}\n```')
    assert a.kind == "other" and a.regions[0].confidence == 0.95


@pytest.fixture
def stub_vision(monkeypatch):
    monkeypatch.setattr(vision_mod, "analyze_image", fake_analyzer)

    async def ask(raw, mime, question):
        return f"Le graphique montre 4 barres ; la plus haute est Jardinage (70). Question: {question[:30]}"

    monkeypatch.setattr(service, "ask_about_image", ask)


def test_upload_scan_end_to_end_stores_assets_and_serves_them(client, stub_vision):
    r = client.post("/documents/upload", files={"file": ("scan_recu_don.png", (FIX / "scan_recu_don.png").read_bytes())})
    assert r.status_code == 201, r.text
    doc = r.json()
    assert doc["detected_family"] == "visual" and doc["language"] == "fr"
    els = client.get(f"/documents/{doc['id']}/structure").json()["elements"]
    img = next(e for e in els if e["type"] == "image")
    assert img["data"]["asset"].endswith(".png") and img["data"]["needs_review"]
    served = client.get(f"/documents/{doc['id']}/assets/{img['id']}")
    assert served.status_code == 200 and served.content[:4] == b"\x89PNG"
    assert client.get(f"/documents/{doc['id']}/assets/e9999").status_code == 404
    assert any(e["metadata"].get("needs_review") for e in els)
    # image documents are read-only for proposals: nothing to replace on an image element
    assert client.post("/proposals", json={"document_id": doc["id"], "base_version": 0, "operation": "replace_paragraph",
                       "target": {"element_id": img["id"]}, "alternatives": [{"content": "x"}]}).status_code == 422


def wait(client, tid):
    for _ in range(200):
        t = client.get(f"/tasks/{tid}").json()
        if t["status"] not in ("queued", "running", "created"):
            return t
        time.sleep(0.05)
    raise AssertionError("timeout")


def test_visual_agent_reports_low_confidence_findings_and_never_edits(client, stub_vision, monkeypatch):
    doc = client.post("/documents/upload", files={"file": ("scan_recu_don.png", (FIX / "scan_recu_don.png").read_bytes())}).json()
    els = client.get(f"/documents/{doc['id']}/structure").json()["elements"]
    low = next(e for e in els if e["metadata"].get("needs_review") and e["type"] == "paragraph")
    plan = json.dumps({"strategy": "single_agent", "complexity": "medium", "tasks": [{"agent": "visual", "goal": "analyse le scan", "document_ids": []}]})
    routes = {"main orchestrator of DocAgent": [plan],
              "Visual Document Agent": [
                  tool_call("get_ocr_confidence", {}, "a"),
                  tool_call("report_finding", {"finding_type": "low_confidence", "severity": "medium",
                            "description": "Le numéro de reçu est lu avec une confiance faible (41 %) : vérification humaine requise.",
                            "evidence": [{"element_id": low["id"], "quote": "n° de reçu 2025-0317"}]}, "b"),
                  '```json\n{"summary": "Un champ à vérifier."}\n```'],
              "Independent Review Agent": ['```json\n{"verdicts": []}\n```']}
    model = RoutedChat(routes=routes)
    monkeypatch.setattr(service, "get_model_chain", lambda role, tools=None, emit=None: ModelChain([Slot("fake:m", model, model)], emit=emit))
    t = client.post("/tasks", json={"document_id": doc["id"], "message": "Analyse ce scan"}).json()
    done = wait(client, t["id"])
    assert done["status"] == "completed", done
    f = client.get(f"/documents/{doc['id']}/findings").json()
    assert len(f) == 1 and f[0]["finding_type"] == "low_confidence"
    assert client.get(f"/documents/{doc['id']}").json()["current_version"] == 0


def test_chat_attachment_is_answered_by_vision_without_subagent(client, stub_vision, monkeypatch):
    doc = client.post("/documents/upload", files={"file": ("r.md", b"# Rapport\n\nTexte du rapport pour la langue du document, assez long.")}).json()
    a = client.post(f"/documents/{doc['id']}/attachments", files={"file": ("g.png", (FIX / "graphique_participants.png").read_bytes())})
    assert a.status_code == 201 and a.json()["mime"] == "image/png"
    assert client.post(f"/documents/{doc['id']}/attachments", files={"file": ("x.txt", b"hello world text")}).status_code == 422
    assert client.get(f"/attachments/{a.json()['id']}").content[:4] == b"\x89PNG"
    model = RoutedChat(routes={"answering a simple question": ["Le graphique indique que Jardinage est l'atelier le plus suivi (70)."]})
    monkeypatch.setattr(service, "get_model_chain", lambda role, tools=None, emit=None: ModelChain([Slot("fake:m", model, model)], emit=emit))
    t = client.post("/tasks", json={"document_id": doc["id"], "message": "Quel atelier a le plus de participants ?",
                                    "attachment_ids": [a.json()["id"]]}).json()
    done = wait(client, t["id"])
    assert done["status"] == "completed" and done["plan"]["strategy"] == "direct"
    assert "Jardinage" in done["output"]["answer"] and client.get(f"/tasks/{t['id']}/agents").json() == []
    sse = client.get(f"/tasks/{t['id']}/events").text
    assert "ask_about_image" in sse and "la plus haute est Jardinage" in sse
    bad = client.post("/tasks", json={"document_id": doc["id"], "message": "x", "attachment_ids": ["ATT-NOPE"]})
    assert bad.status_code == 422
