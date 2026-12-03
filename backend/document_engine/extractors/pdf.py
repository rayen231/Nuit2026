"""Born-digital PDF -> canonical elements with page numbers.

Headings are inferred from font size relative to the body size (most common size by
characters), paragraphs from text blocks, tables from PyMuPDF's table finder.
Scanned PDFs (no text layer) are handled by the visual pipeline, not here.
"""
import re
from collections import Counter
from dataclasses import dataclass

import pymupdf

from document_engine.canonical import ElementBuilder
from document_engine.extractors.forms import acroform_fields
from document_engine.extractors.images import embedded_pdf_images, image_placeholder

BULLET = re.compile(r"^\s*(?:[-*+•–]|\d+[.)])\s+(.*\S)", re.DOTALL)
PAGE_NO = re.compile(r"^(?:page\s*)?\d+(?:\s*/\s*\d+)?$", re.IGNORECASE)


@dataclass
class _Block:
    page: int
    y: float
    text: str
    size: float
    bold: bool
    lines: int
    bbox: tuple[float, float, float, float]
    kind: str = "text"  # text | table | field | image
    rows: list[list[str]] | None = None
    field: dict | None = None
    image: tuple[bytes, str] | None = None


def _block_style(block: dict) -> tuple[str, float, bool, int]:
    parts: list[str] = []
    sizes: Counter = Counter()
    bold_chars = total = 0
    for line in block["lines"]:
        text = "".join(s["text"] for s in line["spans"]).strip()
        if text:
            parts.append(text)
        for s in line["spans"]:
            n = len(s["text"].strip())
            sizes[round(s["size"], 1)] += n
            total += n
            if s["flags"] & 16 or "bold" in s["font"].lower():
                bold_chars += n
    text = " ".join(parts)
    size = sizes.most_common(1)[0][0] if sizes else 0.0
    return text, size, bool(total) and bold_chars / total > 0.6, len(parts)


def _collect(doc: pymupdf.Document, with_images: bool = False) -> list[_Block]:
    blocks: list[_Block] = []
    if with_images:
        for pno, y, data, mime in embedded_pdf_images(doc):
            blocks.append(_Block(pno, y, '', 0, False, 0, (0, y, 0, y), 'image', None, None, (data, mime)))
    for pno, f in acroform_fields(doc):
        w = next((w for w in doc[pno - 1].widgets() if w.field_name == f['name']), None)
        y = (w.rect.y0 + 10) if w else 0.0  # sort just after the label that precedes the widget
        blocks.append(_Block(pno, y, '', 0, False, 0, (0, y, 0, y), 'field', None, f))
    for pno in range(doc.page_count):
        page = doc[pno]
        height = page.rect.height
        tables = []
        try:
            tables = list(page.find_tables().tables)
        except Exception:  # noqa: BLE001 - table finder can fail on odd pages; text still works
            tables = []
        table_boxes = [pymupdf.Rect(t.bbox) for t in tables]
        widget_boxes = [pymupdf.Rect(w.rect) for w in page.widgets() or []]
        for t, box in zip(tables, table_boxes, strict=True):
            rows = [[(c or "").strip() for c in row] for row in t.extract()]
            if rows and any(any(c for c in r) for r in rows):
                blocks.append(
                    _Block(pno + 1, box.y0, "", 0, False, 0, tuple(box), "table", rows)
                )
        for blk in page.get_text("dict")["blocks"]:
            if blk["type"] != 0:
                continue
            text, size, bold, nlines = _block_style(blk)
            if not text:
                continue
            x0, y0, x1, y1 = blk["bbox"]
            center = pymupdf.Point((x0 + x1) / 2, (y0 + y1) / 2)
            if any(center in box for box in table_boxes + widget_boxes):
                continue  # table cells / form-field appearance text are extracted separately
            near_edge = y0 < height * 0.06 or y1 > height * 0.94
            if near_edge and PAGE_NO.match(text):
                continue  # page numbers
            blocks.append(_Block(pno + 1, y0, text, size, bold, nlines, (x0, y0, x1, y1)))
    blocks.sort(key=lambda b: (b.page, b.y))
    return blocks


def extract_pdf(raw: bytes, assets: dict | None = None, mimes: dict | None = None) -> tuple[list, str | None, int]:
    doc = pymupdf.open(stream=raw, filetype="pdf")
    with doc:
        page_count = doc.page_count
        meta_title = (doc.metadata or {}).get("title") or None
        blocks = _collect(doc, with_images=assets is not None)

    sizes: Counter = Counter()
    for blk in blocks:
        if blk.kind == "text":
            sizes[blk.size] += len(blk.text)
    body = sizes.most_common(1)[0][0] if sizes else 11.0

    heading_sizes = sorted(
        {
            b.size
            for b in blocks
            if b.kind == "text" and b.size >= body * 1.15 and len(b.text) <= 160 and b.lines <= 3
        },
        reverse=True,
    )

    def heading_level(blk: _Block) -> int | None:
        if blk.kind != "text" or len(blk.text) > 160 or blk.lines > 3:
            return None
        if blk.size in heading_sizes:
            return min(heading_sizes.index(blk.size) + 1, 6)
        if blk.bold and blk.size >= body * 0.98 and len(blk.text) <= 90 and not blk.text.endswith("."):
            return min(len(heading_sizes) + 1, 6)
        return None

    b = ElementBuilder()
    per_page_par: Counter = Counter()
    title = meta_title
    for blk in blocks:
        if blk.kind == "table":
            flat = "\n".join(" | ".join(r) for r in blk.rows or [])
            per_page_par["t"] += 1
            b.add(
                "table", flat, page=blk.page, data={"rows": blk.rows},
                locator=f"Page {blk.page}, table {per_page_par['t']}",
            )
            continue
        if blk.kind == "image" and blk.image is not None and assets is not None and mimes is not None:
            image_placeholder(b, blk.image[0], blk.image[1], blk.page, "embedded_image",
                              f"Page {blk.page}, embedded image", assets, mimes)
            continue
        if blk.kind == "field":
            f = blk.field or {}
            b.add("field", f.get("value", ""), page=blk.page, data=dict(f),
                  locator=f"Page {blk.page}, field '{f.get('name')}'")
            continue
        level = heading_level(blk)
        if level:
            b.add("heading", blk.text, level=level, page=blk.page,
                  locator=f"Page {blk.page}, heading: {blk.text[:60]}")
            title = title or blk.text
        elif m := BULLET.match(blk.text):
            per_page_par[blk.page] += 1
            b.add("list_item", m.group(1), page=blk.page,
                  locator=f"Page {blk.page}, item {per_page_par[blk.page]}")
        else:
            per_page_par[blk.page] += 1
            b.add("paragraph", blk.text, page=blk.page,
                  locator=f"Page {blk.page}, paragraph {per_page_par[blk.page]}")
    return b.elements, title, page_count
