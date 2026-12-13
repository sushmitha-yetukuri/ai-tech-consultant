"""Human escalation management endpoints."""
from __future__ import annotations

import asyncio
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, status

from app.escalation.service import (EscalationConflict, EscalationCreate, EscalationNotFound,
                                    EscalationResolve, EscalationService, EscalationView)
from retrieval.index import build_indexer

from .auth import require_api_key

router = APIRouter(prefix="/escalations", tags=["escalations"],
                   dependencies=[Depends(require_api_key)])


def _service(request: Request) -> EscalationService:
    service = getattr(request.app.state, "escalation_service", None)
    if service is None:
        query_service = getattr(request.app.state, "query_service", None)
        service = getattr(query_service, "escalations", None)
    if service is None:
        try:
            service = EscalationService(request.app.state.db, build_indexer(request.app.state.db))
        except (RuntimeError, ValueError) as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        request.app.state.escalation_service = service
    return service


@router.post("", response_model=EscalationView, status_code=status.HTTP_201_CREATED)
async def create_escalation(body: EscalationCreate, request: Request) -> EscalationView:
    return await _service(request).create(body.question, body.evidence)


@router.get("", response_model=list[EscalationView])
async def list_escalations(request: Request, status: Literal["open", "resolved", "rejected"] = "open") -> list[EscalationView]:
    return await _service(request).list(status)


@router.post("/{escalation_id}/resolve", response_model=EscalationView)
async def resolve_escalation(escalation_id: UUID, body: EscalationResolve,
                             request: Request) -> EscalationView:
    try:
        async with asyncio.timeout(35):
            return await _service(request).resolve(escalation_id, body.answer)
    except TimeoutError as exc:
        raise HTTPException(status_code=504, detail="Expert answer indexing timed out") from exc
    except EscalationNotFound as exc:
        raise HTTPException(status_code=404, detail="Escalation not found") from exc
    except EscalationConflict as exc:
        raise HTTPException(status_code=409, detail="Escalation is already resolved") from exc
