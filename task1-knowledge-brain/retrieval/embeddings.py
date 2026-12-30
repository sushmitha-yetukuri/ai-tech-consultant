from typing import Protocol

class EmbeddingProvider(Protocol):
    @property
    def dimensions(self) -> int: ...
    async def embed(self, text: str, *, task_type: str = "RETRIEVAL_DOCUMENT") -> list[float]: ...

from app.gemini import GeminiEmbeddingProvider
