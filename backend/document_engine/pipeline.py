"""Upload -> validation -> detection -> extraction -> canonical document."""
from document_engine.canonical import CanonicalDocument, DocumentInfo
from document_engine.detect import Detection, UnsupportedFile, detect
from document_engine.extractors.docx import extract_docx
from document_engine.extractors.pdf import extract_pdf
from document_engine.extractors.text import extract_text
from document_engine.language import detect_language

EXTRACTABLE = {"pdf", "docx", "txt", "markdown"}  # grows as stages land


class NotYetSupported(UnsupportedFile):
    pass


def process(filename: str, raw: bytes, max_bytes: int | None = None) -> tuple[Detection, CanonicalDocument]:
    det = detect(filename, raw) if max_bytes is None else detect(filename, raw, max_bytes)
    if det.format not in EXTRACTABLE or "scanned" in det.flags:
        raise NotYetSupported(
            f"Format '{det.format}' ({', '.join(det.families)}) is detected but not extractable yet"
        )
    page_count: int | None = None
    if det.format == "pdf":
        elements, title, page_count = extract_pdf(raw)
    elif det.format == "docx":
        elements, title = extract_docx(raw)
    else:
        elements, title = extract_text(raw, markdown=det.format == "markdown")
    if not elements:
        raise UnsupportedFile("No readable text found in the document")
    text = "\n".join(e.content for e in elements if e.type != "table")
    info = DocumentInfo(
        title=title,
        language=detect_language(text),
        page_count=page_count,
        source_format=det.format,
        families=det.families,
        flags=det.flags,
    )
    return det, CanonicalDocument(info=info, elements=elements)
