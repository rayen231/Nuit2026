import io
import zipfile

import pymupdf as fitz
import pytest
from docx import Document

from document_engine.detect import UnsupportedFile, detect


def make_pdf(text: str | None, widget: bool = False) -> bytes:
    d = fitz.open()
    p = d.new_page()
    if text:
        p.insert_text((72, 72), text)
    if widget:
        w = fitz.Widget()
        w.field_type = fitz.PDF_WIDGET_TYPE_TEXT
        w.field_name = "nom"
        w.rect = fitz.Rect(72, 120, 300, 140)
        p.add_widget(w)
    return d.tobytes()


def test_text_pdf_is_textual():
    d = detect("a.pdf", make_pdf("Bonjour le monde, ceci est un rapport de test assez long."))
    assert d.format == "pdf" and d.families == ["textual"]


def test_empty_pdf_is_scanned_visual():
    d = detect("scan.pdf", make_pdf(None))
    assert d.families == ["visual"] and "scanned" in d.flags


def test_pdf_with_form_fields_gets_forms_family():
    d = detect("f.pdf", make_pdf("Formulaire de demande d'inscription à remplir.", widget=True))
    assert d.families == ["forms", "textual"] and "has_form_fields" in d.flags


def test_docx_xlsx_distinguished_by_content_not_extension():
    buf = io.BytesIO()
    Document().save(buf)
    assert detect("weird.bin", buf.getvalue()).format == "docx"
    z = io.BytesIO()
    with zipfile.ZipFile(z, "w") as zf:
        zf.writestr("xl/workbook.xml", "<x/>")
    assert detect("x.dat", z.getvalue()).families == ["structured_data"]


@pytest.mark.parametrize(
    "name,raw,fmt,fam",
    [
        ("n.txt", b"Bonjour", "txt", "textual"),
        ("n.md", b"# Titre", "markdown", "textual"),
        ("d.csv", b"a,b\n1,2\n", "csv", "structured_data"),
        ("d.tsv", b"a\tb\n1\t2\n", "tsv", "structured_data"),
        ("f.json", b'{"fields": []}', "json", "forms"),
        ("i.png", b"\x89PNG\r\n\x1a\n" + b"0" * 20, "image", "visual"),
    ],
)
def test_text_and_other_formats(name, raw, fmt, fam):
    d = detect(name, raw)
    assert d.format == fmt and d.primary_family == fam


def test_rejects_bad_files():
    with pytest.raises(UnsupportedFile):
        detect("e.txt", b"")
    with pytest.raises(UnsupportedFile):
        detect("b.bin", b"\x00\x01\x02" * 100)
    with pytest.raises(UnsupportedFile):
        detect("big.txt", b"a" * 11, max_bytes=10)
    with pytest.raises(UnsupportedFile):
        detect("bad.json", b"{not json")
