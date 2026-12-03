import io

from docx import Document

from document_engine.extractors.docx import extract_docx


def make_docx() -> bytes:
    d = Document()
    d.add_heading("Rapport de projet", level=1)
    d.add_paragraph("Ce document présente le projet.")
    d.add_heading("Budget", level=2)
    d.add_paragraph("Poste matériel", style="List Bullet")
    t = d.add_table(rows=2, cols=2)
    t.cell(0, 0).text, t.cell(0, 1).text = "Poste", "Montant"
    t.cell(1, 0).text, t.cell(1, 1).text = "Matériel", "5000"
    d.add_paragraph("")  # empty paragraphs are skipped
    d.add_paragraph("Conclusion du budget.")
    buf = io.BytesIO()
    d.save(buf)
    return buf.getvalue()


def test_docx_order_and_structure():
    els, title = extract_docx(make_docx())
    assert title == "Rapport de projet"
    assert [e.type for e in els] == [
        "heading", "paragraph", "heading", "list_item", "table", "paragraph",
    ]
    table = els[4]
    assert table.data["rows"] == [["Poste", "Montant"], ["Matériel", "5000"]]
    assert table.parent_id == els[2].id
    assert els[5].content == "Conclusion du budget."
    assert els[2].level == 2 and els[2].parent_id == els[0].id
