"""Claude answer generation with output validation, bounded retries, and call accounting."""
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


class ClaudeAnswerer:
    def __init__(self, *, api_key: str, model: str, database: object,
                 timeout_seconds: float = 30.0, max_attempts: int = 2,
                 transport: httpx.AsyncBaseTransport | None = None) -> None:
        self.api_key, self.model, self.database = api_key, model, database
        self.timeout_seconds, self.max_attempts = timeout_seconds, max_attempts
        self.transport = transport
        self.input_rate = _cost_rate("CLAUDE_INPUT_COST_PER_MILLION")
        self.output_rate = _cost_rate("CLAUDE_OUTPUT_COST_PER_MILLION")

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
        raise AnswerGenerationError("Claude did not return a valid grounded answer") from last_error

    async def _call(self, client: httpx.AsyncClient, system_prompt: str,
                    messages: list[dict[str, str]]) -> dict[str, object]:
        payload = {"model": self.model, "max_tokens": 1200, "system": system_prompt,
                   "messages": messages}
        started = time.perf_counter()
        usage: dict[str, object] = {}
        logged = False
        try:
            response = await client.post("https://api.anthropic.com/v1/messages",
                headers={"x-api-key": self.api_key, "anthropic-version": "2023-06-01",
                         "content-type": "application/json"}, json=payload)
            try:
                body = response.json()
                raw_usage = body.get("usage", {}) if isinstance(body, dict) else {}
                usage = raw_usage if isinstance(raw_usage, dict) else {}
            except ValueError:
                body = {}
            await self._log_call(usage, time.perf_counter() - started, self.input_rate, self.output_rate)
            logged = True
            response.raise_for_status()
            if not isinstance(body, dict):
                raise AnswerGenerationError("Claude returned an invalid response")
            return body
        except httpx.HTTPError:
            # The request may have reached the provider; record the call with available usage.
            if not logged:
                await self._log_call(usage, time.perf_counter() - started,
                                     self.input_rate, self.output_rate)
            raise

    async def _log_call(self, usage: dict[str, object], elapsed: float,
                        input_rate: float, output_rate: float) -> None:
        pool = getattr(self.database, "pool", self.database)
        input_tokens = int(usage.get("input_tokens", 0))
        output_tokens = int(usage.get("output_tokens", 0))
        cost = (input_tokens * input_rate + output_tokens * output_rate) / 1_000_000
        async with pool.acquire() as conn:
            await conn.execute("""INSERT INTO llm_calls(task, model, tokens_in, tokens_out, cost, latency_ms, request_id)
                VALUES($1,$2,$3,$4,$5,$6,$7)""", "query_answer", self.model, input_tokens,
                output_tokens, cost, int(elapsed * 1000), request_id.get())


class GeminiAnswerer(ClaudeAnswerer):
    """Reuse the same source validation and retry loop for Gemini responses."""

    def __init__(self, *, api_key: str, model: str, database: object,
                 timeout_seconds: float = 30.0, max_attempts: int = 2) -> None:
        self.api_key, self.model, self.database = api_key, model, database
        self.timeout_seconds, self.max_attempts, self.transport = timeout_seconds, max_attempts, None

    async def _call(self, client: httpx.AsyncClient, system_prompt: str,
                    messages: list[dict[str, str]]) -> dict[str, object]:
        from app.gemini import generate
        try:
            text = await generate(api_key=self.api_key, model=self.model, system=system_prompt,
                contents="\n".join(f"{m['role']}: {m['content']}" for m in messages),
                schema=GroundedAnswer.model_json_schema(), task="query_answer", database=self.database,
                timeout_seconds=self.timeout_seconds)
        except Exception as exc:
            raise AnswerGenerationError("Gemini request failed") from exc
        return {"content": [{"type": "text", "text": text}]}


def _cost_rate(name: str) -> float:
    value = os.environ.get(name, "").strip()
    if not value:
        raise RuntimeError(f"{name} must be set to the configured model price per million tokens")
    rate = float(value)
    if rate < 0:
        raise RuntimeError(f"{name} cannot be negative")
    return rate
