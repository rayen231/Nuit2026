"""Visual tools: image inventory, OCR confidence, and questions about an image (read-only)."""
import json

from langchain_core.tools import BaseTool, tool

from intelligence.tools.documents import ToolContext


def _js(v) -> str:
    return json.dumps(v, ensure_ascii=False, default=str)


def build_visual_tools(ctx: ToolContext) -> dict[str, BaseTool]:
    canon = ctx.canon

    @tool
    def list_images() -> str:
        """Inventory of the images in the document: element id, kind (scan page/chart/photo/...),
        description, OCR confidence, whether a human check is needed, and unreadable parts."""
        imgs = [{"element_id": e.id, "kind": e.data.get("kind"), "page": e.source.page,
                 "description": e.content, "confidence": e.data.get("confidence"),
                 "needs_review": e.data.get("needs_review", False), "unreadable": e.data.get("unreadable", []),
                 "decorative": e.data.get("decorative", False)}
                for e in canon.elements if e.type == "image"]
        return _js({"image_count": len(imgs), "images": imgs})

    @tool
    def get_ocr_confidence() -> str:
        """OCR text regions/tables with their confidence; lists the ones needing human verification."""
        ocr = [e for e in canon.elements if e.metadata.get("source") == "ocr"]
        low = [{"element_id": e.id, "type": e.type, "confidence": e.metadata.get("confidence"),
                "text": e.content[:200], "location": e.source.locator}
               for e in ocr if e.metadata.get("needs_review")]
        avg = round(sum(e.metadata.get("confidence", 0) for e in ocr) / len(ocr), 2) if ocr else None
        return _js({"ocr_elements": len(ocr), "average_confidence": avg, "needs_human_check": low,
                    "image_level_issues": [{"element_id": e.id, "unreadable": e.data.get("unreadable")}
                                           for e in canon.elements if e.type == "image" and e.data.get("unreadable")]})

    @tool
    async def ask_about_image(element_id: str, question: str) -> str:
        """Ask the vision model a precise question about one image element (e.g. 'what is the value of
        the second bar?'). Answers come from the image itself; treat them as unverified."""
        if ctx.get_asset is None or ctx.vision_ask is None:
            return "Error: vision is not available in this session."
        asset = ctx.get_asset(element_id)
        if asset is None:
            return f"Error: '{element_id}' is not an image element of this document."
        raw, mime = asset
        return await ctx.vision_ask(raw, mime, question)

    return {t.name: t for t in (list_images, get_ocr_confidence, ask_about_image)}
