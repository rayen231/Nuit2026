"""Upload -> validation -> detection -> extraction -> canonical document."""
import re

from document_engine.canonical import CanonicalDocument, DocumentInfo
from document_engine.detect import Detection, UnsupportedFile, detect
from document_engine.extractors.docx import extract_docx
from document_engine.extractors.forms import NotAForm, extract_json_form
from document_engine.extractors.images import extract_image_file, extract_scanned_pdf
from document_engine.extractors.pdf import extract_pdf
from document_engine.extractors.tabular import extract_csv, extract_xlsx
from document_engine.extractors.text import extract_text
from document_engine.language import detect_language

EXTRACTABLE = {"pdf", "docx", "txt", "markdown", "csv", "tsv", "xlsx", "json", "image"}  # grows as stages land


def _stem(filename: str) -> str:
    return re.sub(r"\.[^.]+$", "", filename.rsplit("/", 1)[-1]) or "dataset"


class NotYetSupported(UnsupportedFile):
    pass


def process(filename: str, raw: bytes, max_bytes: int | None = None) -> tuple[Detection, CanonicalDocument]:
    det = detect(filename, raw) if max_bytes is None else detect(filename, raw, max_bytes)
    if det.format not in EXTRACTABLE:
        raise NotYetSupported(
            f"Format '{det.format}' ({', '.join(det.families)}) is detected but not extractable yet"
        )
    page_count: int | None = None
    assets: dict[str, bytes] = {}
    mimes: dict[str, str] = {}
    if det.format == "image":
        elements, title, assets, mimes = extract_image_file(raw, det.mime, _stem(filename))
    elif det.format == "pdf" and "scanned" in det.flags:
        elements, title, assets, mimes, page_count = extract_scanned_pdf(raw, _stem(filename))
    elif det.format == "pdf":
        elements, title, page_count = extract_pdf(raw, assets, mimes)
    elif det.format == "docx":
        elements, title = extract_docx(raw, assets, mimes)
    elif det.format in ("csv", "tsv"):
        elements, title = extract_csv(raw, "\t" if det.format == "tsv" else None, _stem(filename))
    elif det.format == "json":
        try:
            elements, title = extract_json_form(raw, _stem(filename))
        except NotAForm as exc:
            raise UnsupportedFile(str(exc)) from exc
    elif det.format == "xlsx":
        elements, title = extract_xlsx(raw, _stem(filename))
    else:
        elements, title = extract_text(raw, markdown=det.format == "markdown")
    if not elements:
        raise UnsupportedFile("No readable text found in the document")
    text = "\n".join(e.content for e in elements if e.type != "table") if det.primary_family not in ("structured_data", "forms") else ""
    info = DocumentInfo(
        title=title,
        language=detect_language(text),
        page_count=page_count,
        source_format=det.format,
        families=det.families,
        flags=det.flags,
    )
    canon = CanonicalDocument(info=info, elements=elements)
    canon._assets.update(assets)
    canon._asset_mimes.update(mimes)
    if assets:
        info.flags.append("has_images")
    return det, canon
