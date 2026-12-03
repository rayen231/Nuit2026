"""File validation, format sniffing (magic bytes + content, not just extension) and families.

A family is not an extension: a PDF may be textual, scanned (visual) and/or a form.
"""
import io
import json
import zipfile
from dataclasses import dataclass, field
from pathlib import PurePath

MAX_BYTES_DEFAULT = 20 * 1024 * 1024

IMAGE_MAGIC = {
    b"\x89PNG\r\n\x1a\n": "image/png",
    b"\xff\xd8\xff": "image/jpeg",
    b"GIF8": "image/gif",
    b"RIFF": "image/webp",  # refined below
}


class UnsupportedFile(ValueError):
    pass


@dataclass
class Detection:
    format: str  # pdf|docx|txt|markdown|csv|tsv|xlsx|json|image
    mime: str
    families: list[str]
    flags: list[str] = field(default_factory=list)

    @property
    def primary_family(self) -> str:
        return self.families[0]


def _looks_text(raw: bytes) -> str | None:
    if b"\x00" in raw[:4096]:
        return None
    for enc in ("utf-8-sig", "utf-16", "latin-1"):
        try:
            text = raw.decode(enc)
        except UnicodeDecodeError:
            continue
        if enc == "utf-16" and not raw.startswith((b"\xff\xfe", b"\xfe\xff")):
            continue
        return text
    return None


def _inspect_pdf(raw: bytes) -> tuple[list[str], list[str]]:
    import pymupdf as fitz

    flags: list[str] = []
    try:
        doc = fitz.open(stream=raw, filetype="pdf")
    except Exception as exc:  # corrupt/encrypted
        raise UnsupportedFile(f"Unreadable PDF: {exc}") from exc
    with doc:
        if doc.needs_pass:
            raise UnsupportedFile("Encrypted PDF is not supported")
        chars = sum(len(doc[i].get_text().strip()) for i in range(min(doc.page_count, 10)))
        sampled = min(doc.page_count, 10) or 1
        has_widgets = any(list(doc[i].widgets() or []) for i in range(min(doc.page_count, 10)))
    families = ["textual"]
    if chars / sampled < 25:  # almost no text layer: scanned
        families = ["visual"]
        flags.append("scanned")
    if has_widgets:
        families.insert(0, "forms")  # a fillable PDF is a form first, a text document second
        flags.append("has_form_fields")
    return families, flags


def detect(filename: str, raw: bytes, max_bytes: int = MAX_BYTES_DEFAULT) -> Detection:
    if not raw:
        raise UnsupportedFile("Empty file")
    if len(raw) > max_bytes:
        raise UnsupportedFile(f"File too large (max {max_bytes // (1024 * 1024)} MB)")
    ext = PurePath(filename).suffix.lower()

    if raw.startswith(b"%PDF-"):
        families, flags = _inspect_pdf(raw)
        return Detection("pdf", "application/pdf", families, flags)

    if raw.startswith(b"PK\x03\x04"):
        try:
            names = set(zipfile.ZipFile(io.BytesIO(raw)).namelist())
        except zipfile.BadZipFile as exc:
            raise UnsupportedFile("Corrupt archive") from exc
        if "word/document.xml" in names:
            return Detection(
                "docx",
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                ["textual"],
            )
        if "xl/workbook.xml" in names:
            return Detection(
                "xlsx",
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                ["structured_data"],
            )
        raise UnsupportedFile("Unsupported Office/zip file")

    for magic, mime in IMAGE_MAGIC.items():
        if raw.startswith(magic):
            if magic == b"RIFF" and raw[8:12] != b"WEBP":
                break
            return Detection("image", mime, ["visual"])

    text = _looks_text(raw)
    if text is None:
        raise UnsupportedFile("Unrecognised binary file")

    stripped = text.lstrip()
    if ext == ".json" or stripped.startswith(("{", "[")):
        try:
            json.loads(text)
            return Detection("json", "application/json", ["forms"])
        except ValueError:
            if ext == ".json":
                raise UnsupportedFile("Invalid JSON") from None
    if ext in (".csv", ".tsv"):
        return Detection(
            "tsv" if ext == ".tsv" else "csv",
            "text/tab-separated-values" if ext == ".tsv" else "text/csv",
            ["structured_data"],
        )
    if ext in (".md", ".markdown"):
        return Detection("markdown", "text/markdown", ["textual"])
    return Detection("txt", "text/plain", ["textual"])
