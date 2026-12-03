"""TXT / Markdown -> canonical elements."""
import re

from document_engine.canonical import ElementBuilder
from document_engine.detect import _looks_text

HEADING = re.compile(r"^(#{1,6})\s+(.*\S)\s*$")
LIST_ITEM = re.compile(r"^\s*(?:[-*+•]|\d+[.)])\s+(.*\S)\s*$")
SETEXT = re.compile(r"^(=+|-+)\s*$")


def decode(raw: bytes) -> str:
    text = _looks_text(raw)
    if text is None:
        raise ValueError("Not a text file")
    return text.replace("\r\n", "\n").replace("\r", "\n")


def extract_text(raw: bytes, markdown: bool) -> tuple[list, str | None]:
    text = decode(raw)
    b = ElementBuilder()
    title: str | None = None
    para: list[str] = []
    n_para = 0

    def flush() -> None:
        nonlocal n_para
        if para:
            n_para += 1
            b.add("paragraph", " ".join(s.strip() for s in para), locator=f"Paragraph {n_para}")
            para.clear()

    lines = text.split("\n")
    i = 0
    while i < len(lines):
        line = lines[i]
        if not line.strip():
            flush()
        elif markdown and (m := HEADING.match(line)):
            flush()
            level = len(m.group(1))
            b.add("heading", m.group(2), level=level, locator=f"Heading: {m.group(2)}")
            title = title or m.group(2)
        elif markdown and i + 1 < len(lines) and SETEXT.match(lines[i + 1]) and not para:
            level = 1 if lines[i + 1].startswith("=") else 2
            b.add("heading", line.strip(), level=level, locator=f"Heading: {line.strip()}")
            title = title or line.strip()
            i += 1
        elif m := LIST_ITEM.match(line):
            flush()
            b.add("list_item", m.group(1), locator=f"List item {len(b.elements) + 1}")
        else:
            para.append(line)
        i += 1
    flush()
    if not markdown and title is None and b.elements:
        title = b.elements[0].content[:80]
    return b.elements, title
