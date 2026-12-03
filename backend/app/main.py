from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app import db
from app.api import documents, proposals, tasks
from app.config import get_settings
from app.tasks import service


def create_app() -> FastAPI:
    settings = get_settings()

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        db.init_db()
        service.recover_after_restart()
        yield

    app = FastAPI(title="DocAgent", lifespan=lifespan)
    app.include_router(documents.router)
    app.include_router(documents.export_router)
    app.include_router(documents.attachment_router)
    app.include_router(proposals.router)
    app.include_router(tasks.router)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.get("/health")
    def health() -> dict:
        return {
            "status": "ok",
            "providers": {
                "gemini": bool(settings.google_api_key),
                "groq": bool(settings.groq_api_key),
            },
        }

    return app


app = create_app()
