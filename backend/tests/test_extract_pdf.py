import pymupdf

from document_engine.extractors.pdf import extract_pdf


def make_pdf() -> bytes:
    d = pymupdf.open()
    p = d.new_page()
    p.insert_text((72, 80), "Rapport de projet", fontsize=22, fontname="hebo")
    p.insert_textbox(
        pymupdf.Rect(72, 100, 520, 200),
        "Ce rapport présente les résultats du projet. Il couvre l'année 2025 en détail "
        "et décrit les actions menées par l'équipe.",
        fontsize=11,
    )
    p.insert_text((72, 230), "Budget", fontsize=16, fontname="hebo")
    p.insert_textbox(
        pymupdf.Rect(72, 245, 520, 330),
        "Le budget total s'élève à 12 000 euros pour l'ensemble des activités prévues.",
        fontsize=11,
    )
    p2 = d.new_page()
    p2.insert_textbox(
        pymupdf.Rect(72, 80, 520, 160),
        "Deuxième page avec une conclusion assez longue pour être un paragraphe normal.",
        fontsize=11,
    )
    p2.insert_text((300, 820), "2", fontsize=9)  # page number: dropped
    return d.tobytes()


def test_pdf_headings_paragraphs_pages():
    els, title, pages = extract_pdf(make_pdf())
    assert pages == 2 and title == "Rapport de projet"
    by_type = [(e.type, e.source.page) for e in els]
    assert by_type == [
        ("heading", 1), ("paragraph", 1), ("heading", 1), ("paragraph", 1), ("paragraph", 2),
    ]
    assert els[0].level == 1 and els[2].level == 2
    assert els[1].parent_id == els[0].id and els[3].parent_id == els[2].id
    assert els[2].parent_id == els[0].id
    assert "12 000 euros" in els[3].content
    assert els[4].source.locator == "Page 2, paragraph 1"
    assert not any(e.content.strip() == "2" for e in els)
