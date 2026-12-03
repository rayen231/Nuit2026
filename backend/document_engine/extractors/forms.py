"""JSON forms and PDF AcroForm fields -> canonical 'field' elements."""
import json

from document_engine.canonical import ElementBuilder
from document_engine.detect import _looks_text
from document_engine.forms import normalize_field


class NotAForm(ValueError):
    pass


def parse_json_form(raw: bytes) -> tuple[str | None, list[dict]]:
    text = _looks_text(raw)
    try:
        data = json.loads(text or "")
    except ValueError as exc:
        raise NotAForm("Invalid JSON") from exc
    fields = data.get("fields") if isinstance(data, dict) else data if isinstance(data, list) else None
    if not isinstance(fields, list) or not fields or not all(isinstance(f, dict) for f in fields):
        raise NotAForm("JSON is not a form: expected {\"fields\": [{name, label, type, required, value...}]}")
    values = data.get("values", {}) if isinstance(data, dict) else {}
    out = []
    for f in fields:
        nf = normalize_field(f)
        if not nf["name"]:
            raise NotAForm("Every field needs a 'name'")
        v = f.get("value", values.get(nf["name"], ""))
        nf["value"] = "" if v is None else ("oui" if v is True else "non" if v is False else str(v))
        out.append(nf)
    title = data.get("title") if isinstance(data, dict) else None
    return title, out


def extract_json_form(raw: bytes, stem: str) -> tuple[list, str]:
    title, fields = parse_json_form(raw)
    b = ElementBuilder()
    b.add("heading", title or stem, level=1, locator=f"Form: {title or stem}")
    for i, f in enumerate(fields, 1):
        b.add("field", f["value"], data={k: v for k, v in f.items() if k != "value"} | {"value": f["value"]},
              locator=f"Field {i} '{f['name']}'")
    return b.elements, title or stem


def acroform_fields(doc) -> list[tuple[int, dict]]:
    out = []
    for pno in range(doc.page_count):
        for w in doc[pno].widgets() or []:
            ftype = {"Text": "text", "CheckBox": "checkbox", "ComboBox": "choice", "ListBox": "choice",
                     "RadioButton": "choice"}.get(w.field_type_string, "text")
            raw = {"name": w.field_name, "label": w.field_label or w.field_name, "type": ftype,
                   "required": bool(w.field_flags & 2), "options": list(w.choice_values or [])}
            nf = normalize_field(raw, "acroform")
            if ftype == "text":  # infer email/date/... from the field name
                nf["field_type"] = normalize_field({**raw, "type": ""})["field_type"]
            v = w.field_value
            nf["value"] = "" if v in (None, "Off", False) else ("oui" if v in ("Yes", True, "On") else str(v))
            out.append((pno + 1, nf))
    return out
