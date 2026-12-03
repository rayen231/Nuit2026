from typing import Annotated

from fastapi import APIRouter, File, HTTPException, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel

from app.config import get_settings
from app.documents import service, versioning
from app.exports import service as exports
from document_engine.detect import UnsupportedFile
from document_engine.pipeline import NotYetSupported

router = APIRouter(prefix="/documents", tags=["documents"])


@router.post("/upload", status_code=201)
async def upload(file: Annotated[UploadFile, File()]) -> dict:
    limit = get_settings().max_upload_bytes
    raw = await file.read(limit + 1)
    try:
        return await service.create_document(file.filename or "document", raw)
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


@router.get("/{doc_id}/versions/{version}")
def version_detail(doc_id: str, version: int) -> dict:
    try:
        number, canon = service.load_version(doc_id, version)
        meta = next(v for v in service.list_versions(doc_id) if v["version_number"] == number)
    except (service.NotFound, StopIteration) as exc:
        raise HTTPException(404, "Document or version not found") from exc
    return {**meta, "info": canon.info, "elements": canon.elements}


class ExportIn(BaseModel):
    format: str = "md"
    version: int | None = None


@router.post("/{doc_id}/exports", status_code=201)
def create_export(doc_id: str, body: ExportIn) -> dict:
    try:
        return exports.create_export(doc_id, body.format, body.version)
    except service.NotFound as exc:
        raise HTTPException(404, "Document or version not found") from exc
    except exports.ExportError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.get("/{doc_id}/exports")
def list_exports(doc_id: str) -> list[dict]:
    try:
        return exports.list_exports(doc_id)
    except service.NotFound as exc:
        raise HTTPException(404, "Document not found") from exc


export_router = APIRouter(tags=["exports"])


@export_router.get("/exports/{eid}")
def get_export(eid: str) -> dict:
    try:
        return exports.get_export(eid)
    except service.NotFound as exc:
        raise HTTPException(404, "Export not found") from exc


@export_router.get("/exports/{eid}/download")
def download(eid: str) -> FileResponse:
    try:
        e = exports.get_export(eid)
    except service.NotFound as exc:
        raise HTTPException(404, "Export not found") from exc
    return FileResponse(get_settings().data_dir / e["storage_key"], filename=e["filename"],
                        media_type=exports.FORMATS[e["format"]])


@router.get("/{doc_id}/assets/{element_id}")
def asset(doc_id: str, element_id: str) -> FileResponse:
    """Serve an extracted image asset (read-only) of the document's CURRENT version."""
    try:
        _, canon = service.load_version(doc_id)
    except service.NotFound as exc:
        raise HTTPException(404, "Document not found") from exc
    el = canon.by_id(element_id)
    key = el.data.get("asset") if el is not None and el.type == "image" else None
    path = get_settings().data_dir / key if key else None
    if path is None or not path.is_file():
        raise HTTPException(404, "Asset not found")
    return FileResponse(path, media_type=el.data.get("mime") or "application/octet-stream")


@router.post("/{doc_id}/attachments", status_code=201)
async def add_attachment(doc_id: str, file: Annotated[UploadFile, File()]) -> dict:
    raw = await file.read(get_settings().max_upload_bytes + 1)
    try:
        return service.create_attachment(doc_id, file.filename or "image", raw)
    except service.NotFound as exc:
        raise HTTPException(404, "Document not found") from exc
    except (ValueError, UnsupportedFile) as exc:
        raise HTTPException(422, str(exc)) from exc


attachment_router = APIRouter(tags=["attachments"])


@attachment_router.get("/attachments/{aid}")
def get_attachment(aid: str) -> FileResponse:
    try:
        a = service.get_attachment(aid)
    except service.NotFound as exc:
        raise HTTPException(404, "Attachment not found") from exc
    return FileResponse(get_settings().data_dir / a["storage_key"], media_type=a["mime"])


@router.post("/{doc_id}/versions/{version}/restore", status_code=201)
def restore(doc_id: str, version: int) -> dict:
    try:
        return versioning.restore_version(doc_id, version)
    except service.NotFound as exc:
        raise HTTPException(404, "Document or version not found") from exc
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc


@router.get("/{doc_id}/diff")
def diff(doc_id: str, a: int, b: int) -> dict:
    try:
        return versioning.diff_versions(doc_id, a, b)
    except service.NotFound as exc:
        raise HTTPException(404, "Document or version not found") from exc
