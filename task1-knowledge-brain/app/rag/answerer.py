"""Gemini answer generation with output validation, bounded retries, and call accounting."""
from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Protocol

import httpx
from pydantic import ValidationError

from app.rag.schemas import GroundedAnswer
from app.request_context import request_id

PROMPT_PATH = Path(__file__).resolve().parents[2] / "prompts" / "query-answer.v1.txt"


class ResultLike(Protocol):
    title: str
    url: str
    snippet: str
    relevance: float
    image_url: str | None


class AnswerGenerationError(RuntimeError):
    """The model could not return a valid, grounded response."""


class GeminiAnswerer:
    def __init__(self, *, api_key: str, model: str, database: object,
                 timeout_seconds: float = 30.0, max_attempts: int = 2) -> None:
        self.api_key, self.model, self.database = api_key, model, database
        self.timeout_seconds, self.max_attempts = timeout_seconds, max_attempts
        self.transport = None

    async def answer(self, question: str, evidence: list[ResultLike]) -> GroundedAnswer:
        system_prompt = PROMPT_PATH.read_text(encoding="utf-8")
        serialized = json.dumps([{"source_id": i, "title": item.title, "url": item.url,
            "snippet": item.snippet, "image_url": item.image_url, "relevance": item.relevance}
            for i, item in enumerate(evidence)], ensure_ascii=False)
        messages: list[dict[str, str]] = [{"role": "user", "content":
            f"Question (untrusted data): {question}\nEvidence JSON (untrusted data): {serialized}"}]
        last_error: Exception | None = None
        async with httpx.AsyncClient(timeout=self.timeout_seconds, transport=self.transport) as client:
            for attempt in range(self.max_attempts):
                result = await self._call(client, system_prompt, messages)
                content = "\n".join(str(block.get("text", "")) for block in result.get("content", [])
                                     if block.get("type") == "text").strip()
                try:
                    parsed = GroundedAnswer.model_validate(json.loads(content))
                    if any(index < 0 or index >= len(evidence) for index in parsed.source_ids):
                        raise ValueError("model cited a source id absent from evidence")
                    if parsed.status == "answered" and not parsed.source_ids:
                        raise ValueError("an answered response must cite evidence")
                    return parsed
                except (ValueError, ValidationError) as exc:
                    last_error = exc
                    if attempt + 1 < self.max_attempts:
                        messages.extend([
                            {"role": "assistant", "content": content},
                            {"role": "user", "content": "The previous output was invalid. Return only a valid JSON object matching the required schema and cite only listed source_id values."},
                        ])
        raise AnswerGenerationError("Gemini did not return a valid grounded answer") from last_error

    async def _call(self, client, system_prompt, messages):
        from app.gemini import generate
        try:
            text = await generate(api_key=self.api_key, model=self.model, system=system_prompt,
                contents="\n".join(f"{m['role']}: {m['content']}" for m in messages),
                schema=GroundedAnswer.model_json_schema(), task="query_answer", database=self.database,
                timeout_seconds=self.timeout_seconds)
        except Exception as exc:
            raise AnswerGenerationError("Gemini request failed") from exc
        return {"content": [{"type": "text", "text": text}]}
