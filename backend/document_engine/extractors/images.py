"""Images and scanned PDFs -> canonical image elements (analysed later by vision), plus
embedded-image extraction for born-digital PDFs / DOCX. All images are read-only."""
import io

import pymupdf

from document_engine.canonical import ElementBuilder

MAX_SCAN_PAGES = 6
MAX_EMBEDDED = 6
MIN_EMBEDDED_PX = 120
DPI = 130


def image_placeholder(b: ElementBuilder, raw: bytes, mime: str, page: int | None, kind: str,
                      locator: str, assets: dict[str, bytes], mimes: dict[str, str]):
    el = b.add("image", "", page=page, locator=locator,
               data={"kind": kind, "mime": mime, "pending_analysis": True, "bytes": len(raw)})
    assets[el.id] = raw
    mimes[el.id] = mime
    return el


def extract_image_file(raw: bytes, mime: str, stem: str):
    b = ElementBuilder()
    assets: dict[str, bytes] = {}
    mimes: dict[str, str] = {}
    b.add("heading", stem, level=1, locator=f"Image: {stem}")
    image_placeholder(b, raw, mime, None, "image_file", "Image", assets, mimes)
    return b.elements, stem, assets, mimes


def extract_scanned_pdf(raw: bytes, stem: str):
    """Scanned (image-only) PDF: render each page to PNG for OCR."""
    doc = pymupdf.open(stream=raw, filetype="pdf")
    b = ElementBuilder()
    assets: dict[str, bytes] = {}
    mimes: dict[str, str] = {}
    b.add("heading", stem, level=1, locator=f"Scanned document: {stem}")
    with doc:
        total = doc.page_count
        for pno in range(min(total, MAX_SCAN_PAGES)):
            png = doc[pno].get_pixmap(dpi=DPI).tobytes("png")
            image_placeholder(b, png, "image/png", pno + 1, "scan_page", f"Page {pno + 1} (scan)", assets, mimes)
    return b.elements, stem, assets, mimes, total


def embedded_pdf_images(doc: "pymupdf.Document") -> list[tuple[int, float, bytes, str]]:
    """(page, y, bytes, mime) of meaningful images embedded in a born-digital PDF."""
    out = []
    seen = set()
    for pno in range(doc.page_count):
        page = doc[pno]
        for info in page.get_images(full=True):
            xref = info[0]
            if xref in seen:
                continue
            seen.add(xref)
            try:
                pix = pymupdf.Pixmap(doc, xref)
                if pix.width < MIN_EMBEDDED_PX or pix.height < MIN_EMBEDDED_PX:
                    continue
                if pix.n - pix.alpha >= 4:  # CMYK -> RGB
                    pix = pymupdf.Pixmap(pymupdf.csRGB, pix)
                rects = page.get_image_rects(xref)
                y = rects[0].y0 if rects else 0.0
                out.append((pno + 1, y, pix.tobytes("png"), "image/png"))
            except Exception:  # noqa: BLE001, S112 - unreadable image: skip, text extraction still works
                continue
            if len(out) >= MAX_EMBEDDED:
                return out
    return out


def embedded_docx_images(raw: bytes) -> list[tuple[bytes, str]]:
    """Images of a DOCX in document order (relationship ids referenced by drawings)."""
    import re
    import zipfile

    z = zipfile.ZipFile(io.BytesIO(raw))
    xml = z.read("word/document.xml").decode("utf8", "ignore")
    rels = z.read("word/_rels/document.xml.rels").decode("utf8", "ignore")
    targets = dict(re.findall(r'Id="([^"]+)"[^>]*Target="([^"]+)"', rels)) | \
        {i: t for t, i in re.findall(r'Target="([^"]+)"[^>]*Id="([^"]+)"', rels)}
    out = []
    for rid in re.findall(r'<a:blip[^>]*r:embed="([^"]+)"', xml):
        t = targets.get(rid)
        if not t:
            continue
        name = "word/" + t.lstrip("/").removeprefix("word/")
        if name in z.namelist():
            mime = "image/png" if name.endswith("png") else "image/jpeg" if name.endswith(("jpg", "jpeg")) else "image/png"
            out.append((z.read(name), mime))
        if len(out) >= MAX_EMBEDDED:
            break
    return out
