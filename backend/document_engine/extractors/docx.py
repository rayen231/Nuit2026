"""DOCX -> canonical elements (body order preserved, tables included)."""
import io
import re

from docx import Document
from docx.table import Table
from docx.text.paragraph import Paragraph

from document_engine.canonical import ElementBuilder
from document_engine.extractors.images import embedded_docx_images, image_placeholder

HEADING_STYLE = re.compile(r"^(?:Heading|Titre)\s*(\d)$", re.IGNORECASE)


def _table_rows(table: Table) -> list[list[str]]:
    return [[c.text.strip() for c in row.cells] for row in table.rows]


def extract_docx(raw: bytes, assets: dict | None = None, mimes: dict | None = None) -> tuple[list, str | None]:
    doc = Document(io.BytesIO(raw))
    b = ElementBuilder()
    title: str | None = doc.core_properties.title or None
    n_para = n_table = n_img = 0
    images = list(embedded_docx_images(raw)) if assets is not None else []
    body = doc.element.body
    for child in body.iterchildren():
        tag = child.tag.rsplit("}", 1)[-1]
        if tag == "p":
            p = Paragraph(child, doc)
            text = p.text.strip()
            if images and child.xpath(".//a:blip"):
                data, mime = images.pop(0)
                n_img += 1
                image_placeholder(b, data, mime, None, "embedded_image", f"Embedded image {n_img}", assets, mimes)
            if not text:
                continue
            style = (p.style.name if p.style is not None else "") or ""
            if style.lower() == "title":
                b.add("heading", text, level=1, locator=f"Title: {text}")
                title = title or text
            elif m := HEADING_STYLE.match(style):
                level = min(int(m.group(1)), 6) or 1
                b.add("heading", text, level=level, locator=f"Heading: {text}")
                title = title or text
            elif "list" in style.lower():
                b.add("list_item", text, locator=f"List item {len(b.elements) + 1}")
            else:
                n_para += 1
                b.add("paragraph", text, locator=f"Paragraph {n_para}")
        elif tag == "tbl":
            n_table += 1
            rows = _table_rows(Table(child, doc))
            flat = "\n".join(" | ".join(r) for r in rows)
            b.add("table", flat, data={"rows": rows}, locator=f"Table {n_table}")
    return b.elements, title
