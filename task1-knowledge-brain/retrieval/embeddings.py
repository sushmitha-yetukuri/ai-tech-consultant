"""Pluggable embeddings with an OpenAI-compatible HTTP implementation."""
from __future__ import annotations

from typing import Protocol

import httpx


class EmbeddingProvider(Protocol):
    @property
    def dimensions(self) -> int: ...

    async def embed(self, text: str, *, task_type: str = "RETRIEVAL_DOCUMENT") -> list[float]: ...


class HttpEmbeddingProvider:
    """Use an explicitly configured embeddings endpoint; no model is hardcoded."""

    def __init__(self, endpoint: str, model: str, dimensions: int, api_key: str | None = None,
                 timeout_seconds: float = 30.0) -> None:
        if not endpoint or not model or dimensions < 1:
            raise ValueError("endpoint, model, and positive dimensions are required")
        self._endpoint, self._model, self._dimensions = endpoint, model, dimensions
        self._api_key, self._timeout = api_key, timeout_seconds

    @property
    def dimensions(self) -> int:
        return self._dimensions

    async def embed(self, text: str, *, task_type: str = "RETRIEVAL_DOCUMENT") -> list[float]:
        headers = {"Authorization": f"Bearer {self._api_key}"} if self._api_key else {}
        async with httpx.AsyncClient(timeout=self._timeout) as client:
            response = await client.post(self._endpoint, headers=headers,
                                         json={"model": self._model, "input": text})
            response.raise_for_status()
            payload = response.json()
        try:
            vector = [float(value) for value in payload["data"][0]["embedding"]]
        except (KeyError, IndexError, TypeError, ValueError) as exc:
            raise ValueError("embedding endpoint returned an invalid response") from exc
        if len(vector) != self._dimensions:
            raise ValueError(f"expected {self._dimensions} embedding values, got {len(vector)}")
        return vector
