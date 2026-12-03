from pathlib import Path

import pytest

from document_engine.pipeline import process

FIX = Path(__file__).resolve().parents[2] / "fixtures"


@pytest.mark.parametrize("name", ["rapport_projet.pdf", "rapport_projet.docx", "rapport_projet.md"])
def test_report_fixture_extracts_consistently(name):
    det, doc = process(name, (FIX / name).read_bytes())
    assert det.primary_family == "textual" and doc.info.language == "fr"
    titles = [h.content for h in doc.outline()]
    for expected in ["1. Introduction", "2. Actions menées", "3. Budget", "4. Calendrier"]:
        assert expected in titles, (name, titles)
    assert not any("Risques" in t or "Conclusion" in t for t in titles)  # planted gap
    text = " ".join(e.content for e in doc.elements)
    assert "12 mars 2019" in text and "2018" in text  # planted contradiction
    assert "48 000" in text and ("52 500" in text)
    budget_section = next(h for h in doc.outline() if "Budget" in h.content)
    assert any(e.parent_id == budget_section.id for e in doc.elements)


def test_pdf_has_a_table_with_totals():
    _, doc = process("r.pdf", (FIX / "rapport_projet.pdf").read_bytes())
    assert any(e.type == "table" and "52 500" in e.content for e in doc.elements)
