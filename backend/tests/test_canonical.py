from document_engine.canonical import CanonicalDocument, DocumentInfo, ElementBuilder


def build():
    b = ElementBuilder()
    b.add("heading", "Titre", level=1)
    b.add("paragraph", "Intro")
    b.add("heading", "Section A", level=2)
    b.add("paragraph", "Texte A")
    b.add("heading", "Section B", level=2)
    b.add("paragraph", "Texte B")
    b.add("heading", "Autre", level=1)
    b.add("paragraph", "Fin")
    return b.elements


def test_ids_sequential_and_parents():
    els = build()
    assert [e.id for e in els][:3] == ["e0001", "e0002", "e0003"]
    assert els[1].parent_id == "e0001"  # intro under Titre
    assert els[3].parent_id == "e0003"  # Texte A under Section A
    assert els[5].parent_id == "e0005"  # Texte B under Section B (A closed)
    assert els[7].parent_id == "e0007"  # Fin under Autre (level 1 closed Titre)
    assert els[0].parent_id is None


def test_next_id_never_reuses():
    doc = CanonicalDocument(
        info=DocumentInfo(source_format="txt", families=["textual"]), elements=build()
    )
    assert doc.next_element_id() == "e0009"
    assert doc.by_id("e0004").content == "Texte A"
    assert [h.content for h in doc.outline()][:2] == ["Titre", "Section A"]
