"""Bounded image fetching and Claude vision descriptions with image-hash caching."""
from __future__ import annotations

import base64
import hashlib
import json
import os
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


class ClaudeVisionDescriber:
    def __init__(self, *, api_key: str, model: str, database: object | None = None,
                 timeout_seconds: float = 45.0, max_bytes: int = MAX_IMAGE_BYTES,
                 provider: str = "anthropic") -> None:
        self.api_key, self.model = api_key, model
        self.database, self.timeout_seconds, self.max_bytes = database, timeout_seconds, max_bytes
        self.provider = provider

    async def describe(self, image: ImageRef, cache: VisionCache, context: str = "") -> tuple[str, str] | None:
        """Return (sha256, description); unsafe/oversized/unreadable assets are skipped."""
        if self.provider == "anthropic":
            try:
                float(os.environ["CLAUDE_INPUT_COST_PER_MILLION"])
                float(os.environ["CLAUDE_OUTPUT_COST_PER_MILLION"])
            except (KeyError, ValueError) as exc:
                raise RuntimeError("Claude input/output cost rates per million tokens must be configured") from exc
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
            if self.provider == "gemini":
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
            data = base64.b64encode(raw).decode("ascii")
            media_type = content_type
            payload = {"model": self.model, "max_tokens": 500,
                       "system": prompt + " Return a JSON object with description (string) and uncertainties (array of strings).",
                       "messages": [{"role": "user", "content": [
                           {"type": "text", "text": f"Article context (untrusted data): {context[:1200]}"},
                           {"type": "image", "source": {"type": "base64", "media_type": media_type,
                                                               "data": data}}]}]}
            description = ""
            for attempt in range(2):
                try:
                    async with httpx.AsyncClient(timeout=self.timeout_seconds) as client:
                        response = await client.post("https://api.anthropic.com/v1/messages",
                            headers={"x-api-key": self.api_key, "anthropic-version": "2023-06-01",
                                     "content-type": "application/json"}, json=payload)
                        response.raise_for_status()
                        result = response.json()
                    raw_output = "\n".join(str(block.get("text", "")) for block in result.get("content", [])
                                            if block.get("type") == "text").strip()
                    parsed = ImageDescription.model_validate(json.loads(raw_output))
                    description = parsed.description
                    if parsed.uncertainties:
                        description += " Uncertain or unreadable: " + "; ".join(parsed.uncertainties)
                    await self._log_call(result.get("usage", {}), time.perf_counter() - started)
                    break
                except (httpx.HTTPError, ValueError, ValidationError):
                    if attempt == 1:
                        return None
                    payload["messages"].append({"role": "assistant", "content": raw_output if 'raw_output' in locals() else ""})
                    payload["messages"].append({"role": "user", "content": "The previous output did not match the required JSON schema. Return valid JSON only."})
            if not description:
                return None
            await cache.put(digest, description)
            return digest, description
        except (httpx.HTTPError, OSError, ValueError):
            return None

    async def _log_call(self, usage: dict[str, object], elapsed: float) -> None:
        if self.database is None:
            return
        pool = getattr(self.database, "pool", self.database)
        if pool is None:
            return
        input_rate = float(os.environ["CLAUDE_INPUT_COST_PER_MILLION"])
        output_rate = float(os.environ["CLAUDE_OUTPUT_COST_PER_MILLION"])
        input_tokens = int(usage.get("input_tokens", 0))
        output_tokens = int(usage.get("output_tokens", 0))
        cost = (input_tokens * input_rate + output_tokens * output_rate) / 1_000_000
        async with pool.acquire() as conn:
            await conn.execute("""INSERT INTO llm_calls(task, model, tokens_in, tokens_out, cost, latency_ms, request_id)
                VALUES($1,$2,$3,$4,$5,$6,$7)""", "image_description", self.model,
                input_tokens, output_tokens, cost,
                int(elapsed * 1000), request_id.get())
