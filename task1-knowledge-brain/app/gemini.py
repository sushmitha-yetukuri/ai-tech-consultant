"""Gemini generation and embedding accounting for the Brain."""
from __future__ import annotations

import logging
import math
import os
import time
from datetime import date
from typing import Any

from google import genai
from google.genai import types
from app.request_context import request_id
from app.pacing import paced_call

log = logging.getLogger("brain.gemini")


def gemini_rates(model: str, today: date | None = None) -> tuple[float, float]:
    """USD per million tokens. Unknown models require explicit rates."""
    day = today or date.today()
    defaults = {
        "gemini-3.5-flash-lite": (0.30, 2.50),
        "gemini-3.6-flash": (0.75, 3.75) if day <= date(2026, 12, 31) else (1.50, 7.50),
    }
    fallback = defaults.get(model)
    raw_in, raw_out = os.getenv("GEMINI_INPUT_COST_PER_MILLION") or None, os.getenv("GEMINI_OUTPUT_COST_PER_MILLION") or None
    if fallback is None and (raw_in is None or raw_out is None):
        raise ValueError(f"Configure Gemini token rates for {model}")
    rates = (float(raw_in) if raw_in is not None else fallback[0],
             float(raw_out) if raw_out is not None else fallback[1])
    if any(not math.isfinite(rate) or rate < 0 for rate in rates):
        raise ValueError("Gemini rates must be finite and nonnegative")
    return rates


def usage_tokens(response: Any) -> tuple[int | None, int | None]:
    usage = getattr(response, "usage_metadata", None)
    if usage is None:
        return None, None
    incoming = getattr(usage, "prompt_token_count", None)
    outgoing = getattr(usage, "candidates_token_count", None)
    thoughts = getattr(usage, "thoughts_token_count", None) or 0
    return incoming, None if outgoing is None else outgoing + thoughts


async def record_call(database: object | None, task: str, model: str, incoming: int | None,
                      outgoing: int | None, cost: float | None, elapsed: float) -> None:
    log.info("gemini_call task=%s model=%s input_tokens=%s output_tokens=%s cost=%s latency_ms=%s request_id=%s",
             task, model, incoming, outgoing, 0, round(elapsed * 1000), request_id.get())
    log.info("actual_cost_usd=0 paid_equivalent_cost_usd=%s billing=free_tier_assumed", cost)
    pool = getattr(database, "pool", database)
    if pool is None:
        return
    async with pool.acquire() as conn:
        await conn.execute("""INSERT INTO llm_calls(task, model, tokens_in, tokens_out, cost, latency_ms, request_id)
            VALUES($1,$2,$3,$4,$5,$6,$7)""", task, model, incoming, outgoing, 0, round(elapsed * 1000), request_id.get())


async def generate(*, api_key: str, model: str, system: str, contents: Any,
                   schema: dict[str, Any], task: str, database: object | None = None,
                   timeout_seconds: float = 60) -> str:
    rates = gemini_rates(model)
    started = time.perf_counter()
    incoming = outgoing = cost = None
    try:
        async with genai.Client(api_key=api_key, http_options=types.HttpOptions(
                timeout=round(timeout_seconds * 1000))).aio as client:
            response = await paced_call(lambda: client.models.generate_content(model=model, contents=contents,
                config=types.GenerateContentConfig(system_instruction=system,
                    response_mime_type="application/json", response_json_schema=schema)))
        incoming, outgoing = usage_tokens(response)
        if incoming is not None and outgoing is not None:
            cost = (incoming * rates[0] + outgoing * rates[1]) / 1_000_000
        return response.text or ""
    finally:
        await record_call(database, task, model, incoming, outgoing, cost, time.perf_counter() - started)


class GeminiEmbeddingProvider:
    def __init__(self, *, api_key: str, model: str, dimensions: int, database: object | None = None) -> None:
        if not api_key or not model or not 1 <= dimensions <= 3072:
            raise ValueError("Gemini embeddings require a key, model and dimension from 1 to 3072")
        self.api_key, self.model, self.dimensions, self.database = api_key, model, dimensions, database

    async def embed(self, text: str, *, task_type: str = "RETRIEVAL_DOCUMENT") -> list[float]:
        started = time.perf_counter()
        incoming = outgoing = cost = None
        raw_rate = os.getenv("GEMINI_EMBEDDING_COST_PER_MILLION")
        rate = float(raw_rate) if raw_rate else (0.15 if self.model == "gemini-embedding-001" else None)
        if rate is not None and (not math.isfinite(rate) or rate < 0):
            raise ValueError("Invalid Gemini embedding rate")
        try:
            async with genai.Client(api_key=self.api_key).aio as client:
                response = await paced_call(lambda: client.models.embed_content(model=self.model, contents=text,
                    config=types.EmbedContentConfig(task_type=task_type, output_dimensionality=self.dimensions)))
            usage = getattr(response, "usage_metadata", None)
            incoming = getattr(usage, "prompt_token_count", None)
            if incoming is not None:
                outgoing = 0
                cost = None if rate is None else incoming * rate / 1_000_000
            values = list(response.embeddings[0].values or []) if response.embeddings else []
            if len(values) != self.dimensions or not all(math.isfinite(x) for x in values):
                raise ValueError("Gemini returned an invalid embedding dimension or value")
            if self.dimensions < 3072:
                norm = math.sqrt(sum(x * x for x in values))
                if norm == 0:
                    raise ValueError("Gemini returned a zero embedding")
                values = [x / norm for x in values]
            return values
        finally:
            # The embedding API does not reliably return token counts. Do not estimate them.
            log.info("embedding_rate_usd_per_million=%s", rate)
            await record_call(self.database, "embedding", self.model, incoming, outgoing, cost, time.perf_counter() - started)
