"""HTTP-only client for the Task 1 knowledge brain."""
from __future__ import annotations

import os
from typing import Protocol

import httpx

from .schemas import BrainQueryResponse


class BrainClient(Protocol):
    async def query(self, question: str) -> BrainQueryResponse | None: ...


class HttpBrainClient:
    def __init__(self, base_url: str | None = None, *, timeout: float = 10.0,
                 retries: int = 1) -> None:
        self.base_url = (base_url or os.getenv("BRAIN_URL", "http://localhost:8000")).rstrip("/")
        self.timeout = timeout
        self.retries = retries

    async def query(self, question: str) -> BrainQueryResponse | None:
        headers = {"x-api-key": os.environ["BRAIN_API_KEY"]} if os.getenv("BRAIN_API_KEY") else {}
        async with httpx.AsyncClient(timeout=self.timeout) as client:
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
