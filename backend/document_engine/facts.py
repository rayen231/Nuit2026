"""Deterministic fact extraction and cross-document matching (no LLM).

A Fact is a labelled value found in a document: amounts, counts, percentages, dates. Labels come
from the words around a number in text, or from "section + row label + column header" in tables.
Matching two documents = same type + similar label + different values => conflict candidate.
"""
import re
import unicodedata
from dataclasses import asdict, dataclass

from document_engine.canonical import CanonicalDocument, Element
from document_engine.forms import parse_date

NUM = re.compile(r"(?<![\w/.-])-?\d{1,3}(?:[   ]\d{3})+(?:[.,]\d+)?(?![\w/])|(?<![\w/.-])-?\d+(?:[.,]\d+)?(?![\w/])")
DATE = re.compile(r"\b\d{1,2}(?:er)?\s+(?:janvier|février|fevrier|mars|avril|mai|juin|juillet|août|aout|septembre|octobre|novembre|décembre|decembre)\s+\d{4}\b|\b\d{4}-\d{2}-\d{2}\b|\b\d{1,2}/\d{1,2}/\d{4}\b", re.IGNORECASE)
MONTHS = {m: i for i, m in enumerate(["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre", "octobre", "novembre", "décembre"], 1)}
STOP = {"les", "des", "une", "pour", "dans", "avec", "sont", "est", "aux", "sur", "par", "que", "qui", "plus", "cette", "ces", "leur", "leurs", "elle", "ils", "mais", "donc", "ainsi", "comme", "entre", "depuis", "tous", "toutes", "tout", "elles", "nous", "vous", "the", "and", "for", "are", "was", "has"}
GENERIC = {"montant", "euros", "total", "valeur", "nombre", "annee", "exercice"}
MONEY_WORDS = ("euro", "€", "eur", "budget", "montant", "cout", "coût", "prix", "salaire", "don", "subvention", "recette", "depense", "dépense")


@dataclass
class Fact:
    type: str  # amount | count | percent | date | year
    value: float | str  # numeric value, or ISO date string
    raw: str
    label: str
    element_id: str
    context: str
    page: int | None = None

    def to_dict(self) -> dict:
        return asdict(self)


def fold(s: str) -> str:
    return unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode().lower()


def tokens(label: str) -> set[str]:
    out = set()
    for t in re.findall(r"[a-z]{3,}", fold(label)):
        if t in STOP:
            continue
        out.add(t[:-1] if t.endswith("s") and len(t) > 4 else t)
    return out


def to_number(raw: str) -> float | None:
    s = re.sub(r"[\s  ]", "", raw).replace(",", ".")
    try:
        return float(s)
    except ValueError:
        return None


def to_iso(raw: str) -> str | None:
    raw = raw.strip().lower()
    if m := re.match(r"(\d{1,2})(?:er)?\s+([a-zéûè]+)\s+(\d{4})", raw):
        mon = MONTHS.get(m.group(2).replace("fevrier", "février").replace("aout", "août").replace("decembre", "décembre"))
        return f"{m.group(3)}-{mon:02d}-{int(m.group(1)):02d}" if mon else None
    d = parse_date(raw)
    return d.isoformat() if d else None


def _text_facts(el: Element, heading: str) -> list[Fact]:
    text = el.content
    out: list[Fact] = []
    taken: list[tuple[int, int]] = []
    for m in DATE.finditer(text):
        iso = to_iso(m.group(0))
        if iso:
            label = " ".join(text[:m.start()].split()[-8:])
            out.append(Fact("date", iso, m.group(0), f"{heading} {label}", el.id, text[max(0, m.start() - 50):m.end() + 40], el.source.page))
            taken.append(m.span())
    lead = re.match(r"\s*\d+[.)]\s", text)  # "3. Budget" / "2) Actions": a section number, not a fact
    for m in NUM.finditer(text):
        if any(a <= m.start() < b for a, b in taken) or (lead and m.start() < lead.end()):
            continue
        n = to_number(m.group(0))
        if n is None:
            continue
        before = " ".join(text[:m.start()].split()[-8:])
        after_words = text[m.end():m.end() + 40].split()[:2]
        after = " ".join(after_words)
        near = fold(before + " " + after)
        if "%" in text[m.end():m.end() + 2]:
            ftype = "percent"
        elif re.fullmatch(r"(19|20)\d{2}", m.group(0).strip()) and after_words[:1] != ["euros"]:
            ftype = "year"
        elif any(w in near for w in MONEY_WORDS) or "€" in text[m.end():m.end() + 3]:
            ftype = "amount"
        else:
            ftype = "count"
        if ftype == "year":
            continue  # years only matter inside dates / labels
        out.append(Fact(ftype, n, m.group(0), f"{heading} {before} {after}", el.id,
                        text[max(0, m.start() - 50):m.end() + 40], el.source.page))
    return out


def _table_facts(el: Element, heading: str) -> list[Fact]:
    rows = el.data.get("rows") or []
    if len(rows) < 2:
        return []
    header, out = rows[0], []
    for r in rows[1:]:
        label = r[0] if r else ""
        for j, cell in enumerate(r[1:], 1):
            n = to_number(cell)
            if n is None or not cell.strip():
                continue
            col = header[j] if j < len(header) else ""
            unit_money = any(w in fold(col) for w in ("euro", "€", "montant", "budget", "cout", "prix"))
            ftype = "amount" if unit_money else "count"
            out.append(Fact(ftype, n, cell.strip(), f"{heading} {label} {col}", el.id,
                            " | ".join(r), el.source.page))
    return out


def extract_document_facts(canon: CanonicalDocument) -> list[Fact]:
    facts: list[Fact] = []
    heading = ""
    for el in canon.elements:
        if el.type == "heading":
            heading = el.content
            facts += _text_facts(el, "")
        elif el.type in ("paragraph", "list_item"):
            facts += _text_facts(el, heading)
        elif el.type == "table":
            facts += _table_facts(el, heading)
        elif el.type == "field" and (v := el.content.strip()):
            n = to_number(v)
            label = f"{el.data.get('label')} {el.data.get('name')}"
            if (iso := to_iso(v)) is not None:
                facts.append(Fact("date", iso, v, label, el.id, f"{label}: {v}", el.source.page))
            elif n is not None:
                facts.append(Fact("count", n, v, label, el.id, f"{label}: {v}", el.source.page))
    return facts


def label_similarity(a: str, b: str) -> float:
    ta, tb = tokens(a), tokens(b)
    if not ta or not tb:
        return 0.0
    shared = ta & tb
    if not (shared - GENERIC):  # only generic words in common (e.g. "montant"): not a match
        return 0.0
    return len(shared) / min(len(ta), len(tb))


@dataclass
class Match:
    a: Fact
    b: Fact
    similarity: float
    agree: bool
    relative_diff: float | None = None

    def to_dict(self) -> dict:
        return {"similarity": round(self.similarity, 2), "agree": self.agree, "relative_diff": self.relative_diff,
                "a": self.a.to_dict(), "b": self.b.to_dict()}


def compare_facts(fa: list[Fact], fb: list[Fact], threshold: float = 0.5, tolerance: float = 0.005) -> list[Match]:
    """Best-match pairing: each fact of A is paired with its most similar same-type fact of B."""
    matches: list[Match] = []

    def gap(a: Fact, b: Fact) -> float:
        if a.type in ("amount", "count", "percent"):
            av, bv = float(a.value), float(b.value)
            return abs(av - bv) / max(abs(av), abs(bv), 1e-9)
        return 0.0 if a.value == b.value else 1.0

    for a in fa:
        cands = [(label_similarity(a.label, b.label), b) for b in fb if a.type == b.type]
        cands = [(s, b) for s, b in cands if s >= threshold]
        if not cands:
            continue
        top = max(s for s, _ in cands)
        # among (almost) equally similar labels pick the closest value: conservative, fewer false alarms
        s, b = min(((s, b) for s, b in cands if s >= top - 0.01), key=lambda sb: gap(a, sb[1]))
        if a.type in ("amount", "count", "percent"):
            av, bv = float(a.value), float(b.value)
            diff = abs(av - bv) / max(abs(av), abs(bv), 1e-9)
            matches.append(Match(a, b, s, diff <= tolerance, round(diff, 4)))
        else:
            matches.append(Match(a, b, s, a.value == b.value))
    return matches
