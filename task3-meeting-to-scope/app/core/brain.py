"""HTTP-only client for the Task 1 knowledge brain."""
from __future__ import annotations

import os
from typing import Protocol
from uuid import uuid4

import httpx

from .schemas import BrainQueryResponse


class BrainClient(Protocol):
    async def query(self, question: str, request_id: str | None = None) -> BrainQueryResponse | None: ...


class HttpBrainClient:
    def __init__(self, base_url: str | None = None, *, timeout: float = 10.0,
                 retries: int = 1, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self.base_url = (base_url or os.getenv("BRAIN_URL", "http://localhost:8000")).rstrip("/")
        self.timeout = timeout
        self.retries = retries
        self.transport = transport

    async def query(self, question: str, request_id: str | None = None) -> BrainQueryResponse | None:
        headers = {"x-api-key": os.environ["BRAIN_API_KEY"]} if os.getenv("BRAIN_API_KEY") else {}
        correlation_id = request_id or uuid4().hex
        if not correlation_id.isprintable() or len(correlation_id) > 128:
            correlation_id = uuid4().hex
        headers["x-request-id"] = correlation_id
        async with httpx.AsyncClient(timeout=self.timeout, transport=self.transport) as client:
            for attempt in range(self.retries + 1):
                try:
                    response = await client.post(f"{self.base_url}/query",
                        json={"question": question, "top_k": 5}, headers=headers)
                    response.raise_for_status()
                    return BrainQueryResponse.model_validate(response.json())
                except (httpx.HTTPError, ValueError):
                    if attempt == self.retries:
                        return None
        return None
