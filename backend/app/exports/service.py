"""Export a document version to a file (md, txt, docx). Pure rendering, no LLM."""
import io
import re
import uuid
from datetime import UTC, datetime

from docx import Document

from app import db
from app.config import get_settings
from app.documents import service as docs
from document_engine.canonical import CanonicalDocument

FORMATS = {"md": "text/markdown", "txt": "text/plain", "json": "application/json", "pdf": "application/pdf",
           "csv": "text/csv", "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
           "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document"}


class ExportError(ValueError):
    pass


def _md_table(rows: list[list[str]]) -> str:
    if not rows:
        return ""
    cols = max(len(r) for r in rows)
    rows = [[*r, *[""] * (cols - len(r))] for r in rows]
    lines = ["| " + " | ".join(rows[0]) + " |", "|" + "---|" * cols]
    lines += ["| " + " | ".join(r) + " |" for r in rows[1:]]
    return "\n".join(lines)


def render_md(canon: CanonicalDocument) -> bytes:
    out = []
    for e in canon.elements:
        if e.type == "heading":
            out.append("#" * (e.level or 1) + " " + e.content)
        elif e.type == "list_item":
            out.append("- " + e.content)
        elif e.type == "table":
            out.append(_md_table(e.data.get("rows", [])))
        else:
            out.append(e.content)
    return ("\n\n".join(out) + "\n").encode("utf-8")


def render_txt(canon: CanonicalDocument) -> bytes:
    return re.sub(r"^#+ ", "", render_md(canon).decode(), flags=re.MULTILINE).encode("utf-8")


def render_docx(canon: CanonicalDocument) -> bytes:
    d = Document()
    for e in canon.elements:
        if e.type == "heading":
            d.add_heading(e.content, min(e.level or 1, 9))
        elif e.type == "list_item":
            d.add_paragraph(e.content, style="List Bullet")
        elif e.type == "table":
            rows = e.data.get("rows", [])
            if rows:
                t = d.add_table(rows=len(rows), cols=max(len(r) for r in rows))
                t.style = "Table Grid"
                for i, r in enumerate(rows):
                    for j, c in enumerate(r):
                        t.cell(i, j).text = c
        else:
            d.add_paragraph(e.content)
    buf = io.BytesIO()
    d.save(buf)
    return buf.getvalue()


def render_json(canon: CanonicalDocument) -> bytes:
    """Form values as JSON (same shape the JSON form extractor reads)."""
    import json as _json
    fields = [{"name": e.data.get("name"), "label": e.data.get("label"), "type": e.data.get("field_type"),
               "required": e.data.get("required", False), "value": e.content}
              for e in canon.elements if e.type == "field"]
    if not fields:
        raise ExportError("This document has no form fields to export as JSON")
    return _json.dumps({"title": canon.info.title, "fields": fields}, ensure_ascii=False, indent=2).encode()


def render_pdf_form(canon: CanonicalDocument, original: bytes) -> bytes:
    """Write the current field values into a copy of the ORIGINAL fillable PDF."""
    import pymupdf
    values = {e.data["name"]: e.content for e in canon.elements if e.type == "field"}
    if not values:
        raise ExportError("This document has no form fields to export as a filled PDF")
    doc = pymupdf.open(stream=original, filetype="pdf")
    for page in doc:
        for w in page.widgets() or []:
            if w.field_name in values:
                w.field_value = values[w.field_name]
                w.update()
    out = doc.tobytes()
    doc.close()
    return out


def _tables(canon: CanonicalDocument) -> list[tuple[str, list[list[str]]]]:
    out, name = [], "Feuille"
    for e in canon.elements:
        if e.type == "heading":
            name = e.content
        elif e.type == "table" and e.data.get("rows"):
            out.append((name, e.data["rows"]))
    return out


def render_csv(canon: CanonicalDocument) -> bytes:
    import csv as _csv

    tables = _tables(canon)
    if not tables:
        raise ExportError("This document has no table to export as CSV")
    buf = io.StringIO()
    w = _csv.writer(buf, delimiter=";")
    w.writerows(tables[0][1])  # first table; use XLSX for several tables
    return ("\ufeff" + buf.getvalue()).encode("utf-8")  # BOM: Excel opens accents correctly


def render_xlsx(canon: CanonicalDocument) -> bytes:
    from openpyxl import Workbook

    tables = _tables(canon)
    if not tables:
        raise ExportError("This document has no table to export as XLSX")
    wb = Workbook()
    wb.remove(wb.active)
    used: set[str] = set()
    for name, rows in tables:
        title = re.sub(r"[\[\]:*?/\\]", "_", name)[:28] or "Feuille"
        while title in used:
            title = title[:25] + f"_{len(used)}"
        used.add(title)
        ws = wb.create_sheet(title)
        for r in rows:
            ws.append([_num(c) for c in r])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _num(v: str):
    t = v.strip().replace("\u00a0", "").replace(" ", "")
    if re.fullmatch(r"-?\d+", t):
        return int(t)
    if re.fullmatch(r"-?\d+[.,]\d+", t):
        return float(t.replace(",", "."))
    return v


def render_pdf_text(canon: CanonicalDocument) -> bytes:
    """Readable PDF of the canonical document (ReportLab): headings, paragraphs, lists, tables."""
    from xml.sax.saxutils import escape

    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    styles = getSampleStyleSheet()
    body = ParagraphStyle("b", parent=styles["BodyText"], fontName="Helvetica", fontSize=10.5, leading=14)
    flow = []
    for e in canon.elements:
        if e.type == "heading":
            flow.append(Paragraph(escape(e.content), styles[f"Heading{min(e.level or 1, 3)}"]))
        elif e.type == "list_item":
            flow.append(Paragraph("• " + escape(e.content), body))
        elif e.type == "table" and e.data.get("rows"):
            rows = [[Paragraph(escape(c), body) for c in r] for r in e.data["rows"][:200]]
            t = Table(rows, repeatRows=1)
            t.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.4, colors.grey),
                                   ("BACKGROUND", (0, 0), (-1, 0), colors.whitesmoke)]))
            flow += [Spacer(1, 4), t, Spacer(1, 6)]
        elif e.type == "field":
            flow.append(Paragraph(f"<b>{escape(str(e.data.get('label') or e.data.get('name')))}</b> : {escape(e.content) or '—'}", body))
        elif e.type == "image":
            flow.append(Paragraph(f"<i>[Image] {escape(e.content[:300])}</i>", body))
        else:
            flow.append(Paragraph(escape(e.content), body))
    if not flow:
        raise ExportError("Nothing to export")
    buf = io.BytesIO()
    SimpleDocTemplate(buf, pagesize=A4, title=canon.info.title or "Document").build(flow)
    return buf.getvalue()


RENDER = {"md": render_md, "txt": render_txt, "docx": render_docx, "json": render_json,
          "csv": render_csv, "xlsx": render_xlsx}


def create_export(doc_id: str, fmt: str, version: int | None = None, user: str = docs.DEFAULT_USER) -> dict:
    if fmt not in RENDER and fmt != "pdf":
        raise ExportError(f"Unsupported export format '{fmt}'. Available: {', '.join(RENDER)}")
    doc = docs.get_document(doc_id)
    number, canon = docs.load_version(doc_id, version)
    eid = f"EXP-{uuid.uuid4().hex[:8].upper()}"
    stem = re.sub(r"\.[^.]+$", "", doc["name"])
    filename = f"{stem}_v{number}.{fmt}"
    key = f"exports/{eid}.{fmt}"
    path = get_settings().data_dir / key
    path.parent.mkdir(parents=True, exist_ok=True)
    if fmt == "pdf":
        if doc["source_format"] == "pdf" and "forms" in doc["families"]:  # fillable form: write values into the original
            content = render_pdf_form(canon, (get_settings().data_dir / doc["original_key"]).read_bytes())
        else:
            content = render_pdf_text(canon)
    else:
        content = RENDER[fmt](canon)
    path.write_bytes(content)
    with db.write() as conn:
        conn.execute("INSERT INTO exports (id, document_id, source_version, format, storage_key,"
                     " filename, status, created_by, created_at) VALUES (?,?,?,?,?,?,'ready',?,?)",
                     (eid, doc_id, number, fmt, key, filename, user, datetime.now(UTC).isoformat()))
        db.audit(conn, "user", user, "export_created", "export", eid, doc_id, {"format": fmt, "version": number})
    return get_export(eid)


def get_export(eid: str) -> dict:
    with db.read() as conn:
        r = conn.execute("SELECT * FROM exports WHERE id=?", (eid,)).fetchone()
    if not r:
        raise docs.NotFound(eid)
    return dict(r)


def list_exports(doc_id: str) -> list[dict]:
    docs.get_document(doc_id)
    with db.read() as conn:
        return [dict(r) for r in conn.execute(
            "SELECT * FROM exports WHERE document_id=? ORDER BY created_at DESC", (doc_id,))]
