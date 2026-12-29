"""POST /query endpoint."""
from __future__ import annotations

import asyncio
import httpx

from fastapi import APIRouter, Depends, HTTPException, Request

from app.config import get_settings
from app.escalation.service import EscalationService
from app.models import QueryRequest, QueryResponse
from app.rag.answerer import AnswerGenerationError, ClaudeAnswerer, GeminiAnswerer
from app.provider_config import llm_provider, selected_model
import os
from app.rag.service import QueryService
from retrieval.index import build_indexer

from .auth import require_api_key

router = APIRouter()


def _query_service(request: Request) -> QueryService:
    service = getattr(request.app.state, "query_service", None)
    if service is not None:
        return service
    settings = get_settings()
    try:
        provider = llm_provider()
        key = os.getenv("GEMINI_API_KEY") if provider == "gemini" else settings.anthropic_api_key
        if not key:
            raise RuntimeError(f"{provider} API is not configured")
        indexer = build_indexer(request.app.state.db)
        answerer_type = GeminiAnswerer if provider == "gemini" else ClaudeAnswerer
        answerer = answerer_type(api_key=key,
            model=selected_model("strong", settings.model_strong), database=request.app.state.db,
            timeout_seconds=settings.llm_timeout_seconds)
    except (RuntimeError, ValueError) as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    service = QueryService(indexer, answerer,
        getattr(request.app.state, "escalation_service", None) or EscalationService(request.app.state.db, indexer))
    request.app.state.query_service = service
    return service


@router.post("/query", response_model=QueryResponse, dependencies=[Depends(require_api_key)])
async def query(body: QueryRequest, request: Request) -> QueryResponse:
    service = _query_service(request)
    settings = get_settings()
    try:
        async with asyncio.timeout(settings.llm_timeout_seconds + 35):
            return await service.query(body.question, body.top_k or 5, request.state.request_id)
    except TimeoutError as exc:
        raise HTTPException(status_code=504, detail="Query timed out") from exc
    except AnswerGenerationError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=502, detail="Claude request failed") from exc
    except (RuntimeError, ValueError) as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
