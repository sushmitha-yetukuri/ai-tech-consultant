"""Typed contracts for the Brain API. `/query` shape is shared with Tasks 2 and 3."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class QueryRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question: str = Field(min_length=1, max_length=2000)
    top_k: int | None = Field(default=None, ge=1, le=20)


class Source(BaseModel):
    title: str
    url: str
    snippet: str
    relevance: float = Field(ge=0.0, le=1.0)
    image_url: str | None = None


class QueryResponse(BaseModel):
    answer: str
    status: Literal["answered", "insufficient_evidence"]
    sources: list[Source] = Field(default_factory=list)
    confidence: float | None = Field(default=None, ge=0.0, le=1.0)
    needs_human: bool
    escalation_id: str | None = None
    request_id: str


class ErrorResponse(BaseModel):
    error: str
    detail: str
    request_id: str


class HealthResponse(BaseModel):
    status: Literal["ok", "degraded"]
    database: Literal["ok", "unavailable"]
    service: str = "knowledge-brain"
