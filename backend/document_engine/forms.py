"""Form model: field normalisation and deterministic validation (no LLM).

A form field lives in a canonical element of type "field":
  content = current value (string); data = {name, label, field_type, required, options,
  constraints{pattern,min,max,min_length,max_length}, required_if{field,equals}, source}.
"""
import re
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

FIELD_TYPES = {"text", "textarea", "number", "integer", "date", "email", "phone", "checkbox", "choice"}
EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[A-Za-z]{2,}$")
PHONE = re.compile(r"^(?:\+33|0033|0)[1-9](?:[ .\-]?\d{2}){4}$")
TRUE = {"oui", "yes", "true", "1", "on", "x", "vrai"}
FALSE = {"non", "no", "false", "0", "off", "faux", ""}


@dataclass
class Issue:
    field: str  # field name
    kind: str  # missing_required | invalid_type | constraint | invalid_option | inconsistent
    message: str


def infer_type(name: str, label: str) -> str:
    key = f"{name} {label}".lower()
    if "mail" in key:
        return "email"
    if any(k in key for k in ("téléphone", "telephone", "tel ", "phone", "mobile")) or key.strip().startswith("tel"):
        return "phone"
    if "date" in key or "naissance" in key:
        return "date"
    if re.search(r"\b(age|âge|nombre|montant|quantité|quantite)\b", key):
        return "integer"
    return "text"


def normalize_field(raw: dict[str, Any], source: str = "json") -> dict[str, Any]:
    name = str(raw.get("name") or raw.get("id") or raw.get("key") or "").strip()
    label = str(raw.get("label") or raw.get("title") or name)
    ftype = str(raw.get("type") or raw.get("field_type") or "").lower()
    ftype = {"string": "text", "int": "integer", "tel": "phone", "select": "choice", "radio": "choice",
             "boolean": "checkbox", "bool": "checkbox"}.get(ftype, ftype)
    if ftype not in FIELD_TYPES:
        ftype = "choice" if raw.get("options") else infer_type(name, label)
    cons = {k: raw[k] for k in ("pattern", "min", "max", "min_length", "max_length") if raw.get(k) not in (None, "")}
    rif = raw.get("required_if") or raw.get("requiredIf")
    return {"name": name, "label": label, "field_type": ftype, "required": bool(raw.get("required", False)),
            "options": [str(o) for o in (raw.get("options") or raw.get("choices") or [])],
            "constraints": cons, "required_if": rif if isinstance(rif, dict) else None, "source": source}


def parse_date(v: str) -> date | None:
    v = v.strip()
    for fmt in ("%Y-%m-%d", "%d/%m/%Y"):
        try:
            return datetime.strptime(v, fmt).date()
        except ValueError:
            continue
    return None


def _num(v: str) -> float | None:
    try:
        return float(v.strip().replace(",", ".").replace(" ", ""))
    except ValueError:
        return None


def validate_value(field: dict[str, Any], value: str) -> list[Issue]:
    """Type + constraint validation of ONE non-empty value."""
    name, t, v = field["name"], field["field_type"], value.strip()
    if not v:
        return []
    out: list[Issue] = []
    c = field.get("constraints", {})
    if t == "email" and not EMAIL.match(v):
        out.append(Issue(name, "invalid_type", f"'{v}' n'est pas une adresse e-mail valide"))
    elif t == "phone" and not PHONE.match(v):
        out.append(Issue(name, "invalid_type", f"'{v}' n'est pas un numéro de téléphone français valide"))
    elif t == "date":
        d = parse_date(v)
        if d is None:
            out.append(Issue(name, "invalid_type", f"'{v}' n'est pas une date valide (AAAA-MM-JJ ou JJ/MM/AAAA)"))
        else:
            lo = parse_date(str(c["min"])) if "min" in c else None
            hi = parse_date(str(c["max"])) if "max" in c else None
            if lo and d < lo or hi and d > hi:
                out.append(Issue(name, "constraint", f"date {v} hors de l'intervalle autorisé"))
    elif t in ("number", "integer"):
        n = _num(v)
        if n is None or (t == "integer" and n != int(n)):
            out.append(Issue(name, "invalid_type", f"'{v}' n'est pas un {'entier' if t == 'integer' else 'nombre'} valide"))
        else:
            if "min" in c and n < float(c["min"]):
                out.append(Issue(name, "constraint", f"{v} est inférieur au minimum {c['min']}"))
            if "max" in c and n > float(c["max"]):
                out.append(Issue(name, "constraint", f"{v} est supérieur au maximum {c['max']}"))
    elif t == "checkbox" and v.lower() not in TRUE | FALSE:
        out.append(Issue(name, "invalid_type", f"'{v}' n'est pas une valeur oui/non valide"))
    elif t == "choice" and field.get("options") and v.lower() not in {o.lower() for o in field["options"]}:
        out.append(Issue(name, "invalid_option", f"'{v}' n'est pas parmi les choix : {', '.join(field['options'])}"))
    if "pattern" in c and not re.fullmatch(str(c["pattern"]), v):
        out.append(Issue(name, "constraint", f"'{v}' ne respecte pas le format attendu ({c['pattern']})"))
    if "min_length" in c and len(v) < int(c["min_length"]):
        out.append(Issue(name, "constraint", f"trop court (min {c['min_length']} caractères)"))
    if "max_length" in c and len(v) > int(c["max_length"]):
        out.append(Issue(name, "constraint", f"trop long (max {c['max_length']} caractères)"))
    return out


def is_required(field: dict[str, Any], values: dict[str, str]) -> bool:
    if field.get("required"):
        return True
    rif = field.get("required_if")
    if rif and rif.get("field"):
        other = values.get(str(rif["field"]), "").strip().lower()
        want = str(rif.get("equals", "")).strip().lower()
        return other == want if want else other not in ("", "non", "no", "false", "0")
    return False


def validate_form(fields: list[dict[str, Any]], today: date | None = None) -> list[Issue]:
    """Required (incl. conditional), types, constraints, and cross-field consistency."""
    today = today or date.today()
    values = {f["name"]: str(f.get("value", "")) for f in fields}
    issues: list[Issue] = []
    for f in fields:
        v = values[f["name"]]
        if not v.strip() and is_required(f, values):
            why = "" if f.get("required") else f" (requis car « {f['required_if']['field']} » = {f['required_if'].get('equals', 'renseigné')})"
            issues.append(Issue(f["name"], "missing_required", f"Champ obligatoire vide : {f['label']}{why}"))
        issues += validate_value(f, v)
    # cross-field consistency
    by_kind = {f["name"]: f for f in fields}
    births = [n for n in by_kind if "naissance" in n.lower() or "birth" in n.lower()]
    ages = [n for n in by_kind if re.fullmatch(r"(age|âge)", n.lower()) or n.lower().startswith("age")]
    for b in births:
        bd = parse_date(values[b])
        for a in ages:
            n = _num(values[a])
            if bd and n is not None:
                real = today.year - bd.year - ((today.month, today.day) < (bd.month, bd.day))
                if abs(real - n) > 1:
                    issues.append(Issue(a, "inconsistent", f"L'âge déclaré ({values[a]}) ne correspond pas à la date de naissance {values[b]} (≈ {real} ans)"))
    starts = [n for n in by_kind if re.search(r"(début|debut|start|from)", n.lower())]
    ends = [n for n in by_kind if re.search(r"(fin|end|to)$", n.lower()) or "date_fin" in n.lower()]
    for s_ in starts:
        for e_ in ends:
            ds, de = parse_date(values[s_]), parse_date(values[e_])
            if ds and de and de < ds:
                issues.append(Issue(e_, "inconsistent", f"La date de fin ({values[e_]}) précède la date de début ({values[s_]})"))
    return issues
