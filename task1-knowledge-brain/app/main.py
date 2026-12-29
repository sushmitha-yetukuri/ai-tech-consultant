"""Knowledge Brain API (port 8000). Part 1: health + typed /query contract (501)."""
from __future__ import annotations

import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from typing import AsyncIterator

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse

from app.config import get_settings
from app.request_context import request_id
from app.db import Database, PostgresDatabase
from app.models import ErrorResponse, HealthResponse
from app.escalation.service import EscalationService
from app.routes import ingestion as ingestion_routes
from app.routes import escalations as escalation_routes
from app.routes import query as query_routes
from ingestion.config import IngestionSettings
from scheduler.refresh import RefreshScheduler


def _default_database() -> Database:
    s = get_settings()
    return PostgresDatabase(s.database_url, s.migrations_dir, s.embedding_dim)


def create_app(db: Database | None = None, auto_migrate: bool | None = None, *,
               api_key: str | None = None, query_service: object | None = None,
               escalation_service: EscalationService | None = None,
               refresh_scheduler: RefreshScheduler | None = None) -> FastAPI:
    settings = get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        database = db if db is not None else _default_database()
        migrate = get_settings().auto_migrate if auto_migrate is None else auto_migrate
        await database.connect()
        if migrate:
            await database.migrate()
        app.state.db = database
        app.state.api_key = settings.brain_api_key if api_key is None else api_key
        app.state.query_service = query_service
        app.state.escalation_service = escalation_service
        scheduler = refresh_scheduler or RefreshScheduler(database, IngestionSettings())
        app.state.refresh_scheduler = scheduler
        await scheduler.start()
        try:
            yield
        finally:
            await scheduler.close()
            await database.close()

    app = FastAPI(
        title="Knowledge Brain",
        version="0.1.0",
        description="Shared knowledge service for the Inbox Agent and Meeting-to-Scope.",
        lifespan=lifespan,
    )

    @app.middleware("http")
    async def request_id_middleware(request: Request, call_next):  # type: ignore[no-untyped-def]
        candidate = request.headers.get("x-request-id", "")
        valid_candidate = candidate and len(candidate) <= 128 and candidate.isprintable()
        request.state.request_id = candidate if valid_candidate else uuid.uuid4().hex
        token = request_id.set(request.state.request_id)
        try:
            response = await call_next(request)
        finally:
            request_id.reset(token)
        response.headers["x-request-id"] = request.state.request_id
        return response

    @app.get("/health", response_model=HealthResponse)
    async def health(request: Request) -> JSONResponse:
        db_ok = await request.app.state.db.ping()
        body = HealthResponse(status="ok" if db_ok else "degraded",
                              database="ok" if db_ok else "unavailable")
        return JSONResponse(body.model_dump(), status_code=200 if db_ok else 503)

    @app.exception_handler(RequestValidationError)
    async def request_validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
        body = ErrorResponse(error="invalid_request", detail="Request validation failed.",
                             request_id=request.state.request_id)
        return JSONResponse(body.model_dump(), status_code=422)

    app.include_router(query_routes.router)
    app.include_router(escalation_routes.router)
    app.include_router(ingestion_routes.router)

    ui_dir = Path(__file__).resolve().parents[1] / "ui"

    @app.get("/", include_in_schema=False)
    async def chat_page() -> FileResponse:
        return FileResponse(ui_dir / "index.html")

    @app.get("/expert", include_in_schema=False)
    async def expert_page() -> FileResponse:
        return FileResponse(ui_dir / "expert.html")

    return app


app = create_app()
