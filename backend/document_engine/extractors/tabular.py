"""CSV / TSV / XLSX -> canonical table elements (row 0 = header, all values kept as strings)."""
import csv
import io
from datetime import date, datetime

from document_engine.canonical import ElementBuilder, table_preview
from document_engine.detect import _looks_text

MAX_ROWS = 5000


def _clean(rows: list[list[str]]) -> list[list[str]]:
    while rows and not any(c.strip() for c in rows[-1]):
        rows.pop()
    if not rows:
        return rows
    width = max(len(r) for r in rows)
    while width and not any(len(r) > width - 1 and r[width - 1].strip() for r in rows):
        width -= 1  # drop trailing empty columns
    header = [(h.strip() or f"col_{i + 1}") for i, h in enumerate((rows[0] + [""] * width)[:width])]
    return [header] + [([c for c in r] + [""] * width)[:width] for r in rows[1:]]


def _add_table(b: ElementBuilder, title: str, rows: list[list[str]], sheet: str | None) -> None:
    truncated = len(rows) - 1 > MAX_ROWS
    if truncated:
        rows = rows[: MAX_ROWS + 1]
    b.add("heading", title, level=1, locator=f"Sheet: {title}" if sheet else f"Dataset: {title}")
    b.add("table", table_preview(rows), data={"rows": rows, "sheet": sheet, "truncated": truncated,
                                              "n_rows": len(rows) - 1, "n_cols": len(rows[0])},
          locator=(f"Sheet '{sheet}', table" if sheet else "Dataset table"))


def extract_csv(raw: bytes, delimiter_hint: str | None, stem: str) -> tuple[list, str]:
    text = _looks_text(raw)
    if text is None:
        raise ValueError("Not a text file")
    sample = text[:8192]
    try:
        delim = csv.Sniffer().sniff(sample, delimiters=",;\t|").delimiter
    except csv.Error:
        delim = delimiter_hint or ","
    if delimiter_hint == "\t":
        delim = "\t"
    rows = _clean([[c for c in r] for r in csv.reader(io.StringIO(text), delimiter=delim)])
    if len(rows) < 2:
        raise ValueError("The dataset has no data rows")
    b = ElementBuilder()
    _add_table(b, stem, rows, None)
    return b.elements, stem


def _cell(v: object) -> str:
    if v is None:
        return ""
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    if isinstance(v, datetime):
        return v.date().isoformat() if v.time().isoformat() == "00:00:00" else v.isoformat(sep=" ")
    if isinstance(v, date):
        return v.isoformat()
    return str(v)


def extract_xlsx(raw: bytes, stem: str) -> tuple[list, str]:
    from openpyxl import load_workbook

    wb = load_workbook(io.BytesIO(raw), read_only=True, data_only=True)
    b = ElementBuilder()
    for ws in wb.worksheets:
        rows = _clean([[_cell(c) for c in row] for row in ws.iter_rows(values_only=True)])
        if len(rows) >= 2:
            _add_table(b, ws.title, rows, ws.title)
    wb.close()
    if not b.elements:
        raise ValueError("The workbook has no sheet with data")
    return b.elements, stem
