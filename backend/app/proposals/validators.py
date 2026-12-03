"""Deterministic proposal checks (no LLM): fact preservation of numbers, dates, named entities."""
import re
import unicodedata

MONTHS = (
    "janvier|février|fevrier|mars|avril|mai|juin|juillet|août|aout|septembre|octobre|"
    "novembre|décembre|decembre|january|february|march|april|may|june|july|august|"
    "september|october|november|december"
)
NUMBER = re.compile(r"\d+(?:[   .,]\d{3})*(?:[.,]\d+)?")
DATE = re.compile(rf"\b\d{{1,2}}(?:er)?\s+(?:{MONTHS})(?:\s+\d{{4}})?\b|\b\d{{1,2}}/\d{{1,2}}/\d{{2,4}}\b", re.IGNORECASE)
ENTITY = re.compile(r"(?<![.!?]\s)(?<!^)\b[A-ZÀ-ÖØ-Þ][\wÀ-ÿ'’-]{2,}")


def _norm_number(s: str) -> str:
    return re.sub(r"[   .,]", "", s) if re.fullmatch(r"\d+(?:[   .,]\d{3})+", s) else s.replace(",", ".")


def _fold(s: str) -> str:
    return unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode().lower()


def extract_facts(text: str) -> dict[str, set[str]]:
    dates = {_fold(re.sub(r"\s+", " ", m.group(0))) for m in DATE.finditer(text)}
    stripped = DATE.sub(" ", text)
    numbers = {_norm_number(m.group(0)) for m in NUMBER.finditer(stripped)}
    entities = {m.group(0) for m in ENTITY.finditer(text)}
    return {"numbers": numbers, "dates": dates, "entities": entities}


def fact_preservation(original: str, proposed: str) -> tuple[str, list[str]]:
    """Return ('passed'|'flagged', issues). Facts in the original missing from the proposal."""
    before, after = extract_facts(original), extract_facts(proposed)
    folded_after = _fold(proposed)
    issues: list[str] = []
    for n in sorted(before["numbers"] - after["numbers"]):
        issues.append(f"Number '{n}' from the original is missing")
    for d in sorted(before["dates"] - after["dates"]):
        issues.append(f"Date '{d}' from the original is missing")
    for e in sorted(before["entities"]):
        if _fold(e) not in folded_after:
            issues.append(f"Name '{e}' from the original is missing")
    # new numbers/dates introduced by the rewrite are also suspicious
    for n in sorted(after["numbers"] - before["numbers"]):
        issues.append(f"New number '{n}' introduced (not in the original)")
    for d in sorted(after["dates"] - before["dates"]):
        issues.append(f"New date '{d}' introduced (not in the original)")
    return ("passed" if not issues else "flagged"), issues
