"""Vision enrichment: turn pending image elements into descriptions + OCR text elements."""
from document_engine.canonical import (
    CanonicalDocument,
    Element,
    SourceRef,
    recompute_structure,
    table_preview,
)
from document_engine.language import detect_language
from document_engine.vision import Analyzer, needs_review


class _Ids:
    def __init__(self, canon: CanonicalDocument):
        self.n = int(canon.next_element_id()[1:])

    def next(self) -> str:
        i = f"e{self.n:04d}"
        self.n += 1
        return i


def _el(ids: _Ids, type_: str, content: str, page: int | None, locator: str, *, data: dict | None = None,
        metadata: dict | None = None, level: int | None = None) -> Element:
    return Element(id=ids.next(), type=type_, content=content, level=level,  # type: ignore[arg-type]
                   source=SourceRef(page=page, order=0, locator=locator), data=data or {},
                   metadata=metadata or {})


async def enrich_with_vision(canon: CanonicalDocument, analyzer: Analyzer) -> int:
    """Analyse every pending image. Returns how many were analysed. Never raises per-image."""
    ids = _Ids(canon)
    done = 0
    for el in [e for e in canon.elements if e.type == "image" and e.data.get("pending_analysis")]:
        raw = canon._assets.get(el.id)
        mime = canon._asset_mimes.get(el.id, "image/png")
        if raw is None:
            continue
        try:
            a = await analyzer(raw, mime, f"This is {el.data.get('kind', 'an image')} ({el.source.locator}).")
        except Exception as exc:  # noqa: BLE001 - vision unavailable: keep the image, flag it
            el.data.update(pending_analysis=False, analysis_error=str(exc)[:200], needs_review=True)
            el.content = "(image non analysée : service de vision indisponible)"
            continue
        el.data.update(pending_analysis=False, decorative=a.decorative, unreadable=a.unreadable,
                       language=a.language)
        if a.kind != "other":
            el.data["kind"] = a.kind
        text_conf = [r.confidence for r in a.regions] + [t.confidence for t in a.tables]
        el.data["confidence"] = round(sum(text_conf) / len(text_conf), 2) if text_conf else None
        el.data["needs_review"] = bool(a.unreadable) or any(needs_review(c) for c in text_conf)
        el.content = a.description.strip() or "(image sans description)"
        fresh: list[Element] = []  # OCR text goes right after the image, with per-region confidence
        for k, r in enumerate(a.regions, 1):
            kind = {"heading": "heading", "list_item": "list_item"}.get(r.type, "paragraph")
            fresh.append(_el(ids, kind, r.text, el.source.page, f"{el.source.locator}, OCR region {k}",
                             level=2 if kind == "heading" else None,
                             metadata={"source": "ocr", "confidence": r.confidence,
                                       "needs_review": needs_review(r.confidence), "image_element": el.id}))
        for k, t in enumerate(a.tables, 1):
            rows = [r for r in t.rows if r]
            if not rows:
                continue
            width = max(len(r) for r in rows)
            rows = [[*r, *[""] * (width - len(r))] for r in rows]
            fresh.append(_el(ids, "table", table_preview(rows), el.source.page,
                             f"{el.source.locator}, OCR table {k}",
                             data={"rows": rows, "n_rows": len(rows) - 1, "n_cols": width},
                             metadata={"source": "ocr", "confidence": t.confidence,
                                       "needs_review": needs_review(t.confidence), "image_element": el.id}))
        at = canon.elements.index(el) + 1
        canon.elements[at:at] = fresh
        done += 1
    recompute_structure(canon.elements)
    text = "\n".join(e.content for e in canon.elements if e.type in ("paragraph", "heading", "list_item"))
    canon.info.language = canon.info.language or detect_language(text)
    return done
