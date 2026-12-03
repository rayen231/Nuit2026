from typing import Annotated

from fastapi import APIRouter, File, HTTPException, UploadFile

from app.config import get_settings
from app.documents import service
from document_engine.detect import UnsupportedFile
from document_engine.pipeline import NotYetSupported

router = APIRouter(prefix="/documents", tags=["documents"])


@router.post("/upload", status_code=201)
async def upload(file: Annotated[UploadFile, File()]) -> dict:
    limit = get_settings().max_upload_bytes
    raw = await file.read(limit + 1)
    try:
        return service.create_document(file.filename or "document", raw)
    except NotYetSupported as exc:
        raise HTTPException(415, str(exc)) from exc
    except UnsupportedFile as exc:
        raise HTTPException(422, str(exc)) from exc


@router.get("")
def list_documents() -> list[dict]:
    return service.list_documents()


@router.get("/{doc_id}")
def get_document(doc_id: str) -> dict:
    try:
        return service.get_document(doc_id)
    except service.NotFound as exc:
        raise HTTPException(404, "Document not found") from exc


@router.get("/{doc_id}/versions")
def versions(doc_id: str) -> list[dict]:
    try:
        return service.list_versions(doc_id)
    except service.NotFound as exc:
        raise HTTPException(404, "Document not found") from exc


@router.get("/{doc_id}/structure")
def structure(doc_id: str, version: int | None = None) -> dict:
    try:
        number, canon = service.load_version(doc_id, version)
    except service.NotFound as exc:
        raise HTTPException(404, "Document or version not found") from exc
    return {
        "version": number,
        "info": canon.info,
        "outline": [
            {"id": h.id, "level": h.level, "title": h.content, "page": h.source.page}
            for h in canon.outline()
        ],
        "elements": canon.elements,
    }
