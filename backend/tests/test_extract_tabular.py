from pathlib import Path

from document_engine.pipeline import process

FIX = Path(__file__).resolve().parents[2] / "fixtures"


def test_dirty_csv_extracts_with_semicolon_and_header():
    det, doc = process("beneficiaires_sales.csv", (FIX / "beneficiaires_sales.csv").read_bytes())
    assert det.format == "csv" and det.primary_family == "structured_data"
    table = next(e for e in doc.elements if e.type == "table")
    rows = table.data["rows"]
    assert rows[0] == ["id", "nom", "email", "date_inscription", "age", "ville", "montant_don"]
    assert len(rows) == 22 and table.data["n_rows"] == 21 and rows[9][4] == "250"
    assert "rows in total" in table.content
    assert doc.info.title == "beneficiaires_sales"


def test_xlsx_sheets_become_headed_tables():
    _, doc = process("budget_projet.xlsx", (FIX / "budget_projet.xlsx").read_bytes())
    heads = [e.content for e in doc.elements if e.type == "heading"]
    assert heads == ["Budget", "Participants"]
    budget = next(e for e in doc.elements if e.type == "table")
    assert budget.data["rows"][-1] == ["Total", "55200"] and budget.data["sheet"] == "Budget"


def test_tsv_and_latin1_csv():
    _, doc = process("t.tsv", "a\tb\n1\té\n".encode("latin-1"))
    assert next(e for e in doc.elements if e.type == "table").data["rows"] == [["a", "b"], ["1", "é"]]
    _, doc = process("c.csv", b"x,y\n1,2\n3,4\n")
    assert next(e for e in doc.elements if e.type == "table").data["rows"][2] == ["3", "4"]
