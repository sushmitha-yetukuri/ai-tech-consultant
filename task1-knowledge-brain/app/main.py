"""Knowledge Brain API (port 8000). Part 1: health + typed /query contract (501)."""
from __future__ import annotations

import logging
import uuid
from contextlib import asynccontextmanager
from typing import AsyncIterator

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app.config import get_settings
from app.db import Database, PostgresDatabase
from app.models import ErrorResponse, HealthResponse, QueryRequest, QueryResponse

log = logging.getLogger("brain")


def _default_database() -> Database:
    s = get_settings()
    return PostgresDatabase(s.database_url, s.migrations_dir, s.embedding_dim)


def create_app(db: Database | None = None, auto_migrate: bool | None = None) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        database = db if db is not None else _default_database()
        migrate = get_settings().auto_migrate if auto_migrate is None else auto_migrate
        await database.connect()
        if migrate:
            await database.migrate()
        app.state.db = database
        yield
        await database.close()

    app = FastAPI(
        title="Knowledge Brain",
        version="0.1.0",
        description="Shared knowledge service for the Inbox Agent and Meeting-to-Scope.",
        lifespan=lifespan,
    )

    @app.middleware("http")
    async def request_id_middleware(request: Request, call_next):  # type: ignore[no-untyped-def]
        request.state.request_id = request.headers.get("x-request-id") or uuid.uuid4().hex
        response = await call_next(request)
        response.headers["x-request-id"] = request.state.request_id
        return response

    @app.get("/health", response_model=HealthResponse)
    async def health(request: Request) -> JSONResponse:
        db_ok = await request.app.state.db.ping()
        body = HealthResponse(status="ok" if db_ok else "degraded",
                              database="ok" if db_ok else "unavailable")
        return JSONResponse(body.model_dump(), status_code=200 if db_ok else 503)

    @app.post(
        "/query",
        response_model=QueryResponse,
        responses={501: {"model": ErrorResponse}},
    )
    async def query(body: QueryRequest, request: Request) -> JSONResponse:
        err = ErrorResponse(
            error="not_implemented",
            detail="/query is implemented in Part 4.",
            request_id=request.state.request_id,
        )
        return JSONResponse(err.model_dump(), status_code=501)

    return app


app = create_app()
