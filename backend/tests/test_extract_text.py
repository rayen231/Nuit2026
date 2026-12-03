from document_engine.extractors.text import extract_text

MD = """# Rapport annuel

Introduction sur
deux lignes.

## Budget

- Poste un
- Poste deux

Le budget total est de 12 000 euros.

Sous-titre
----------

Texte final.
"""


def test_markdown_structure():
    els, title = extract_text(MD.encode(), markdown=True)
    assert title == "Rapport annuel"
    kinds = [(e.type, e.content) for e in els]
    assert kinds[0] == ("heading", "Rapport annuel")
    assert kinds[1] == ("paragraph", "Introduction sur deux lignes.")
    assert ("list_item", "Poste deux") in kinds
    assert ("heading", "Sous-titre") in kinds
    budget = next(e for e in els if e.content == "Budget")
    assert budget.level == 2 and budget.parent_id == els[0].id
    assert next(e for e in els if e.content.startswith("Le budget")).parent_id == budget.id


def test_plain_text_paragraphs_and_crlf():
    els, title = extract_text("Premier bloc\r\nsuite.\r\n\r\nDeuxième bloc.".encode(), False)
    assert [e.content for e in els] == ["Premier bloc suite.", "Deuxième bloc."]
    assert title.startswith("Premier")
    assert els[1].source.locator == "Paragraph 2"


def test_latin1_text_decodes():
    els, _ = extract_text("Café déjà".encode("latin-1"), False)
    assert "Caf" in els[0].content
