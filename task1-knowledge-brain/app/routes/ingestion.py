"""Daily ingestion controls and page rollback endpoints."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from scheduler.refresh import (NoPreviousVersion, RefreshReport, RefreshStatus,
                               RollbackNotFound)

from .auth import require_api_key

router = APIRouter(prefix="/ingestion", tags=["ingestion"],
                   dependencies=[Depends(require_api_key)])


class RollbackRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    url: str = Field(min_length=8, max_length=2048)


@router.post("/run", response_model=RefreshReport)
async def run_ingestion(request: Request) -> RefreshReport:
    return await request.app.state.refresh_scheduler.run_once()


@router.get("/status", response_model=RefreshStatus)
async def ingestion_status(request: Request) -> RefreshStatus:
    return await request.app.state.refresh_scheduler.status()


@router.post("/rollback", response_model=dict[str, str])
async def rollback_article(body: RollbackRequest, request: Request) -> dict[str, str]:
    if not body.url.startswith(("https://", "http://")):
        raise HTTPException(status_code=422, detail="url must use http or https")
    try:
        article = await request.app.state.refresh_scheduler.rollback(body.url)
    except RollbackNotFound as exc:
        raise HTTPException(status_code=404, detail="Page not found in ingestion manifest") from exc
    except NoPreviousVersion as exc:
        raise HTTPException(status_code=409, detail="No stored version is available for rollback") from exc
    except (RuntimeError, ValueError) as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    return {"url": article.url, "title": article.title, "content_hash": article.content_hash,
            "status": "restored"}
