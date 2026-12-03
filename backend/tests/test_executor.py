import pytest

from app.proposals.executor import PatchError, apply_operation, current_original
from app.proposals.models import Operation, parse_content, parse_target
from document_engine.canonical import CanonicalDocument, DocumentInfo, ElementBuilder


def doc() -> CanonicalDocument:
    b = ElementBuilder()
    b.add("heading", "Titre", level=1)           # e0001
    b.add("paragraph", "Intro")                  # e0002
    b.add("heading", "Budget", level=2)          # e0003
    b.add("paragraph", "Total 100")              # e0004
    b.add("table", "A | B\n1 | 2", data={"rows": [["A", "B"], ["1", "2"]]})  # e0005
    b.add("heading", "Fin", level=2)             # e0006
    b.add("paragraph", "Merci")                  # e0007
    return CanonicalDocument(
        info=DocumentInfo(title="Titre", source_format="md", families=["textual"]),
        elements=b.elements,
    )


def orig(d, op, target, content):
    o = Operation(op)
    return current_original(d, o, parse_target(o, target), parse_content(o, content))


def test_replace_does_not_mutate_input_and_checks_original():
    d = doc()
    new = apply_operation(d, "replace_paragraph", {"element_id": "e0002"}, "Intro", "Nouvelle intro")
    assert new.by_id("e0002").content == "Nouvelle intro" and d.by_id("e0002").content == "Intro"
    with pytest.raises(PatchError) as e:
        apply_operation(d, "replace_paragraph", {"element_id": "e0002"}, "Autre", "x")
    assert e.value.code == "target_changed"


def test_replace_rejects_table_and_missing():
    d = doc()
    with pytest.raises(PatchError):
        apply_operation(d, "replace_paragraph", {"element_id": "e0005"}, d.by_id("e0005").content, "x")
    with pytest.raises(PatchError) as e:
        apply_operation(d, "replace_paragraph", {"element_id": "e9999"}, "x", "y")
    assert e.value.code == "target_missing"


def test_delete_section_removes_subtree_and_reparents():
    d = doc()
    new = apply_operation(d, "delete_section", {"element_id": "e0003"}, "Budget", {})
    assert [e.id for e in new.elements] == ["e0001", "e0002", "e0006", "e0007"]
    assert new.by_id("e0006").parent_id == "e0001"


def test_insert_section_after_section_keeps_ids_stable():
    d = doc()
    new = apply_operation(
        d, "insert_section", {"after_element_id": "e0003"}, None,
        {"heading": "Risques", "level": 2, "paragraphs": ["Aucun risque majeur."]},
    )
    assert [e.id for e in new.elements] == [
        "e0001", "e0002", "e0003", "e0004", "e0005", "e0008", "e0009", "e0006", "e0007",
    ]
    assert new.by_id("e0009").parent_id == "e0008" and new.by_id("e0008").parent_id == "e0001"
    assert [e.source.order for e in new.elements] == list(range(9))


def test_change_cells_updates_data_and_flat_content():
    d = doc()
    changes = {"changes": [{"row": 1, "col": 1, "value": "99"}]}
    original = orig(d, "change_cells", {"element_id": "e0005"}, changes)
    new = apply_operation(d, "change_cells", {"element_id": "e0005"}, original, changes)
    assert new.by_id("e0005").data["rows"][1][1] == "99" and "99" in new.by_id("e0005").content
    with pytest.raises(PatchError):
        orig(d, "change_cells", {"element_id": "e0005"}, {"changes": [{"row": 9, "col": 0, "value": "x"}]})


def test_set_metadata():
    d = doc()
    new = apply_operation(d, "set_metadata", {"key": "title"}, "Titre", "Nouveau titre")
    assert new.info.title == "Nouveau titre" and d.info.title == "Titre"


def test_delete_rows_keeps_header_and_requires_valid_rows():
    d = doc()
    content = {"rows": [1]}
    original = orig(d, "delete_rows", {"element_id": "e0005"}, content)
    assert original == [{"row": 1, "values": ["1", "2"]}]
    new = apply_operation(d, "delete_rows", {"element_id": "e0005"}, original, content)
    assert new.by_id("e0005").data["rows"] == [["A", "B"]] and len(d.by_id("e0005").data["rows"]) == 2
    with pytest.raises(PatchError):
        orig(d, "delete_rows", {"element_id": "e0005"}, {"rows": [0]})  # header cannot be deleted
