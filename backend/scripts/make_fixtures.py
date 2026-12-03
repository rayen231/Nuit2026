"""Generate the French demo fixtures into ../fixtures (deterministic).

rapport_projet.{pdf,docx,md}: an association activity report with PLANTED problems used by later
stages: a date contradiction (2018 vs 12 mars 2019), a participants contradiction (120 vs 150), a
budget total (48 000) that disagrees with the table sum (52 500), and no 'Risques' / 'Conclusion'
section. Do not "fix" these: they are test data.
"""
import io
from pathlib import Path

import pymupdf
from docx import Document

OUT = Path(__file__).resolve().parents[2] / "fixtures"

TITLE = "Rapport d'activité 2025 - Les Jardins Partagés"
SECTIONS = [
    ("1. Introduction", [
        "L'association Les Jardins Partagés a été créée le 12 mars 2019 afin de développer "
        "l'agriculture urbaine dans le quartier. Elle compte aujourd'hui 120 participants actifs.",
        "Ce rapport présente les actions menées en 2025, le budget et le calendrier prévu.",
    ]),
    ("2. Actions menées", [
        "Depuis sa fondation en 2018, l'association a installé huit jardins collectifs. "
        "En 2025, 150 participants ont pris part aux ateliers de jardinage et de compostage.",
        "Les ateliers ont lieu chaque samedi matin et sont ouverts à tous les habitants.",
    ]),
    ("3. Budget", [
        "Le budget total de l'exercice s'élève à 48 000 euros, financé par la mairie et par des dons.",
    ]),
    ("4. Calendrier", [
        "Les prochains ateliers débuteront en septembre 2026. L'assemblée générale se tiendra "
        "au mois de juin.",
    ]),
]
TABLE = [["Poste", "Montant (euros)"], ["Matériel", "12 000"], ["Salaires", "30 000"],
         ["Communication", "10 500"], ["Total", "52 500"]]
TABLE_AFTER = "3. Budget"


def make_md() -> str:
    out = [f"# {TITLE}\n"]
    for head, paras in SECTIONS:
        out.append(f"## {head}\n")
        out += [p + "\n" for p in paras]
        if head == TABLE_AFTER:
            out.append("\n".join(f"- {r[0]} : {r[1]}" for r in TABLE[1:]) + "\n")
    return "\n".join(out)


def make_docx() -> bytes:
    d = Document()
    d.add_heading(TITLE, 1)
    for head, paras in SECTIONS:
        d.add_heading(head, 2)
        for p in paras:
            d.add_paragraph(p)
        if head == TABLE_AFTER:
            t = d.add_table(rows=len(TABLE), cols=2)
            for i, row in enumerate(TABLE):
                for j, cell in enumerate(row):
                    t.cell(i, j).text = cell
    buf = io.BytesIO()
    d.save(buf)
    return buf.getvalue()


def make_pdf() -> bytes:
    doc = pymupdf.open()
    page = doc.new_page()
    y = 80.0

    def need(h: float) -> None:
        nonlocal page, y
        if y + h > 780:
            page, y = doc.new_page(), 80.0

    def text(s: str, size: float, font: str, h: float) -> None:
        nonlocal y
        need(h)
        while True:  # grow the box until the text fits (insert_textbox returns <0 otherwise)
            rect = pymupdf.Rect(72, y, 523, y + h)
            if page.insert_textbox(rect, s, fontsize=size, fontname=font) >= 0:
                break
            h += 6
        y += h + 10

    text(TITLE, 20, "hebo", 50)
    for head, paras in SECTIONS:
        text(head, 15, "hebo", 24)
        for p in paras:
            text(p, 11, "helv", 15 * (len(p) // 85 + 1))
        if head == TABLE_AFTER:
            need(len(TABLE) * 22 + 10)
            for i, row in enumerate(TABLE):
                top = y + i * 22
                for j, cell in enumerate(row):
                    x = 72 + j * 200
                    page.draw_rect(pymupdf.Rect(x, top, x + 200, top + 22), width=0.8)
                    page.insert_text((x + 6, top + 15), cell, fontsize=10)
            y += len(TABLE) * 22 + 20
    return doc.tobytes()


if __name__ == "__main__":
    OUT.mkdir(exist_ok=True)
    (OUT / "rapport_projet.md").write_text(make_md(), encoding="utf-8")
    (OUT / "rapport_projet.docx").write_bytes(make_docx())
    (OUT / "rapport_projet.pdf").write_bytes(make_pdf())
    print("fixtures written to", OUT)
