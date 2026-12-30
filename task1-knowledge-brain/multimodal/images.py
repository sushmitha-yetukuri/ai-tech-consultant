"""Bounded image fetching and Gemini vision descriptions with image-hash caching."""
from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path
from typing import Protocol

import httpx
from pydantic import BaseModel, Field, ValidationError

from ingestion.models import ImageRef
from app.request_context import request_id

PROMPT_PATH = Path(__file__).with_name("prompts") / "image-description.v1.txt"
MAX_IMAGE_BYTES = 8 * 1024 * 1024
ALLOWED_TYPES = {"image/jpeg", "image/png", "image/webp", "image/gif"}


class ImageDescription(BaseModel):
    description: str = Field(min_length=1, max_length=4000)
    uncertainties: list[str] = Field(default_factory=list)


class VisionCache(Protocol):
    async def get(self, image_hash: str) -> str | None: ...
    async def put(self, image_hash: str, description: str) -> None: ...


class GeminiVisionDescriber:
    def __init__(self, *, api_key: str, model: str, database: object | None = None,
                 timeout_seconds: float = 45.0, max_bytes: int = MAX_IMAGE_BYTES,
) -> None:
        self.api_key, self.model = api_key, model
        self.database, self.timeout_seconds, self.max_bytes = database, timeout_seconds, max_bytes

    async def describe(self, image: ImageRef, cache: VisionCache, context: str = "") -> tuple[str, str] | None:
        """Return (sha256, description); unsafe/oversized/unreadable assets are skipped."""
        if not image.url.lower().startswith(("https://", "http://")):
            return None
        started = time.perf_counter()
        try:
            async with httpx.AsyncClient(timeout=self.timeout_seconds, follow_redirects=False) as client:
                async with client.stream("GET", image.url, headers={"Accept": ",".join(sorted(ALLOWED_TYPES))}) as response:
                    if response.status_code != 200:
                        return None
                    content_type = response.headers.get("content-type", "").split(";", 1)[0].lower()
                    if content_type not in ALLOWED_TYPES:
                        return None
                    chunks: list[bytes] = []
                    size = 0
                    async for part in response.aiter_bytes():
                        size += len(part)
                        if size > self.max_bytes:
                            return None
                        chunks.append(part)
            raw = b"".join(chunks)
            if not raw:
                return None
            digest = hashlib.sha256(raw).hexdigest()
            cached = await cache.get(digest)
            if cached is not None:
                return digest, cached
            prompt = PROMPT_PATH.read_text(encoding="utf-8")
            from app.gemini import generate
            from google.genai import types
            for _ in range(2):
                try:
                    text = await generate(api_key=self.api_key, model=self.model,
                        system=prompt, contents=[f"Article context (untrusted data): {context[:1200]}",
                            types.Part.from_bytes(data=raw, mime_type=content_type)],
                        schema=ImageDescription.model_json_schema(), task="image_description",
                        database=self.database, timeout_seconds=self.timeout_seconds)
                    parsed = ImageDescription.model_validate_json(text)
                    description = parsed.description + (" Uncertain or unreadable: " + "; ".join(parsed.uncertainties)
                        if parsed.uncertainties else "")
                    await cache.put(digest, description)
                    return digest, description
                except (ValueError, ValidationError):
                    continue
                except Exception:
                    return None
            return None
        except (httpx.HTTPError, OSError, ValueError):
            return None

