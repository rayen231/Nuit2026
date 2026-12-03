from pathlib import Path

from document_engine.facts import compare_facts, extract_document_facts, label_similarity, to_iso
from document_engine.pipeline import process

FIX = Path(__file__).resolve().parents[2] / "fixtures"


def facts(name):
    return extract_document_facts(process(name, (FIX / name).read_bytes())[1])


def test_text_and_table_facts_have_labels_and_types():
    f = facts("rapport_projet.md")
    amounts = {x.value for x in f if x.type == "amount"}
    assert 48000 in amounts
    counts = {x.value: x.label for x in f if x.type == "count"}
    assert 120 in counts and "participants" in counts[120].lower() and 150 in counts
    dates = {x.value for x in f if x.type == "date"}
    assert "2019-03-12" in dates
    x = facts("budget_projet.xlsx")
    tab = {(round(a.value), a.label.split()[-3]) for a in x if a.type == "amount"}
    assert any(v == 55200 for v, _ in tab) and any(a.type == "count" and a.value == 135 for a in x)


def test_date_normalisation_and_label_similarity():
    assert to_iso("12 mars 2019") == "2019-03-12" and to_iso("12/03/2019") == "2019-03-12"
    assert label_similarity("Budget total de l'exercice s'élève à euros", "Budget Total Montant (euros)") >= 0.5
    assert label_similarity("montant euros", "Montant total") == 0.0  # only generic words shared


def test_report_vs_budget_conflicts_are_found_deterministically():
    ms = compare_facts(facts("rapport_projet.pdf"), facts("budget_projet.xlsx"))
    conflicts = [m for m in ms if not m.agree]
    pairs = {(m.a.value, m.b.value) for m in conflicts}
    assert (48000, 55200) in pairs  # report text total vs workbook total
    assert (12000, 13500) in pairs and (30000, 31200) in pairs  # matériel / salaires rows
    agrees = {(m.a.value, m.b.value) for m in ms if m.agree}
    assert (10500, 10500) in agrees  # communication matches: no false alarm
    assert (120, 135) in pairs or (150, 135) in pairs  # participants differ
