"""Generate the French demo fixtures into ../fixtures (deterministic).

rapport_projet.{pdf,docx,md}: an association activity report with PLANTED problems used by later
stages: a date contradiction (2018 vs 12 mars 2019), a participants contradiction (120 vs 150), a
budget total (48 000) that disagrees with the table sum (52 500), and no 'Risques' / 'Conclusion'
section. Do not "fix" these: they are test data.
"""
import io
import json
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


def make_dirty_csv() -> str:
    """Beneficiaries dataset (';' delimiter) with PLANTED data-quality problems.

    Planted: exact duplicate row (id 7 twice), same person twice with different id (Marie Dupont),
    missing emails, invalid emails, mixed date formats, impossible age (250) and negative age,
    negative donation, city case/whitespace variants, outlier donation (48000).
    """
    header = "id;nom;email;date_inscription;age;ville;montant_don"
    rows = [
        "1;Marie Dupont;marie.dupont@example.fr;2024-03-12;34;Lyon;50",
        "2;Jean Martin;jean.martin@example.fr;2024-03-15;45;Paris;30",
        "3;Sophie Bernard;sophie.bernard@example.fr;12/04/2024;29;Lyon;20",
        "4;Karim Benali;karim.benali@example.fr;2024-04-20;52;Marseille;100",
        "5;Claire Petit;;2024-05-02;38;Paris;25",
        "6;Lucas Moreau;lucas.moreau@example;2024-05-09;41;Lille;40",
        "7;Emma Leroy;emma.leroy@example.fr;2024-05-11;27;Nantes;15",
        "7;Emma Leroy;emma.leroy@example.fr;2024-05-11;27;Nantes;15",
        "8;Hugo Roux;hugo.roux@example.fr;15/05/2024;250;Lyon;35",
        "9;Léa Fournier;lea.fournier@example.fr;2024-05-21;31;lyon;60",
        "10;Nathan Girard;nathan.girard@example.fr;2024-06-01;36;PARIS ;45",
        "11;Chloé Lambert;;2024-06-03;44;Marseille;20",
        "12;Maxime Bonnet;maxime.bonnet@example.fr;2024-06-10;-5;Lille;10",
        "13;Inès Faure;ines.faure@example.fr;2024-06-14;33;Nantes;-30",
        "14;Marie Dupont;marie.dupont@example.fr;2024-06-18;34;Lyon;50",
        "15;Thomas Andre;thomas.andre@example.fr;2024-06-21;48;Paris;48000",
        "16;Camille Mercier;camille.mercier@example.fr;2024-07-02;39;Lille;55",
        "17;Julien Blanc;julien.blanc@example.fr;2024-07-05;42;Marseille;25",
        "18;Laura Garnier;laura.garnier@example.fr;07/07/2024;30;Nantes;35",
        "19;Antoine Chevalier;antoine.chevalier@example.fr;2024-07-12;37;Paris;40",
        "20;Sarah Lopez;sarah.lopez@example.fr;2024-07-19;28;Lyon;30",
    ]
    return "\n".join([header, *rows]) + "\n"


def make_form_json() -> str:
    """Registration form (JSON) with PLANTED problems: missing required (email, adresse), invalid
    e-mail format, impossible date (31/02), age vs birth date mismatch, conditional field missing
    (enfants=oui but no nombre), invalid phone, option outside the allowed choices."""
    form = {
        "title": "Demande d'inscription - Atelier jardinage",
        "fields": [
            {"name": "nom", "label": "Nom", "type": "text", "required": True, "value": "Dupont"},
            {"name": "prenom", "label": "Prénom", "type": "text", "required": True, "value": "Marie"},
            {"name": "email", "label": "Adresse e-mail", "type": "email", "required": True, "value": ""},
            {"name": "telephone", "label": "Téléphone", "type": "phone", "value": "06 12 34"},
            {"name": "date_naissance", "label": "Date de naissance", "type": "date", "required": True, "value": "31/02/1980"},
            {"name": "age", "label": "Âge", "type": "integer", "min": 0, "max": 120, "value": "17"},
            {"name": "adresse", "label": "Adresse postale", "type": "text", "required": True, "value": ""},
            {"name": "atelier", "label": "Atelier choisi", "type": "choice", "required": True,
             "options": ["Jardinage", "Compostage", "Cuisine"], "value": "Poterie"},
            {"name": "enfants", "label": "Venez-vous avec des enfants ?", "type": "choice", "options": ["oui", "non"], "value": "oui"},
            {"name": "nombre_enfants", "label": "Nombre d'enfants", "type": "integer", "min": 1,
             "required_if": {"field": "enfants", "equals": "oui"}, "value": ""},
            {"name": "date_debut", "label": "Date de début souhaitée", "type": "date", "value": "2026-09-10"},
            {"name": "date_fin", "label": "Date de fin", "type": "date", "value": "2026-06-01"},
        ],
    }
    return json.dumps(form, ensure_ascii=False, indent=2) + "\n"


def make_form_pdf() -> bytes:
    """AcroForm PDF with fillable fields (some filled badly)."""
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 70), "Formulaire d'adhésion - Les Jardins Partagés", fontsize=16, fontname="hebo")
    page.insert_text((72, 95), "Merci de compléter tous les champs obligatoires.", fontsize=10)
    fields = [("nom", "Nom", "Martin"), ("prenom", "Prénom", ""), ("email", "E-mail", "jean.martin@@example.fr"),
              ("telephone", "Téléphone", "0612345678"), ("date_naissance", "Date de naissance", "12/04/1985")]
    for i, (name, label, value) in enumerate(fields):
        y = 130 + i * 40
        page.insert_text((72, y + 14), label, fontsize=11)
        w = pymupdf.Widget()
        w.field_type = pymupdf.PDF_WIDGET_TYPE_TEXT
        w.field_name, w.field_label, w.field_value = name, label, value
        w.rect = pymupdf.Rect(220, y, 500, y + 22)
        w.field_flags = 2 if name in ("nom", "prenom", "email") else 0  # 2 = required
        page.add_widget(w)
    return doc.tobytes()


def make_budget_xlsx() -> bytes:
    """Budget workbook for the cross-document stage: totals DISAGREE with the report (planted)."""
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.title = "Budget"
    ws.append(["Poste", "Montant (euros)"])
    for row in [("Matériel", 13500), ("Salaires", 31200), ("Communication", 10500)]:
        ws.append(list(row))
    ws.append(["Total", 55200])
    ws2 = wb.create_sheet("Participants")
    ws2.append(["Atelier", "Participants"])
    for row in [("Jardinage", 70), ("Compostage", 65)]:
        ws2.append(list(row))
    ws2.append(["Total", 135])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


if __name__ == "__main__":
    OUT.mkdir(exist_ok=True)
    (OUT / "rapport_projet.md").write_text(make_md(), encoding="utf-8")
    (OUT / "rapport_projet.docx").write_bytes(make_docx())
    (OUT / "rapport_projet.pdf").write_bytes(make_pdf())
    (OUT / "beneficiaires_sales.csv").write_text(make_dirty_csv(), encoding="utf-8")
    (OUT / "budget_projet.xlsx").write_bytes(make_budget_xlsx())
    (OUT / "demande_inscription.json").write_text(make_form_json(), encoding="utf-8")
    (OUT / "formulaire_adhesion.pdf").write_bytes(make_form_pdf())
    print("fixtures written to", OUT)
