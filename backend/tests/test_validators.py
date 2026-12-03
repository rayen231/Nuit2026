from app.proposals.validators import fact_preservation


def test_preserved_facts_pass_even_when_reworded():
    status, issues = fact_preservation(
        "Le budget total est de 12 000 euros, voté le 12 mars 2019 par Marie Dupont.",
        "Marie Dupont a voté, le 12 mars 2019, un budget total de 12 000 euros.",
    )
    assert status == "passed", issues


def test_missing_and_new_facts_flagged():
    status, issues = fact_preservation(
        "Le budget est de 12 000 euros le 3 mars 2020.",
        "Le budget est de 15 000 euros.",
    )
    assert status == "flagged"
    text = " ".join(issues)
    assert "12000" in text and "15000" in text and "3 mars 2020" in text


def test_number_format_variants_equivalent():
    assert fact_preservation("Total : 12 000 euros", "Total : 12000 euros")[0] == "passed"
    assert fact_preservation("Taux de 3,5 %", "Taux de 3.5 %")[0] == "passed"
