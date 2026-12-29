"""Gemini structured generation for the Scope pipeline."""
from __future__ import annotations

import json
import logging
import math
import os
import time
from datetime import date
from pathlib import Path
from typing import Callable, TypeVar

from google import genai
from google.genai import types
from pydantic import BaseModel, ValidationError

from app.core.llm import StructuredOutputError
from app.core.request_context import request_id

T = TypeVar("T", bound=BaseModel)
log = logging.getLogger("scope.llm")


def gemini_rates(model: str) -> tuple[float, float]:
    defaults = {"gemini-3.5-flash-lite": (0.30, 2.50),
                "gemini-3.6-flash": (0.75, 3.75) if date.today() <= date(2026, 12, 31) else (1.50, 7.50)}
    fallback = defaults.get(model)
    a, b = os.getenv("GEMINI_INPUT_COST_PER_MILLION") or None, os.getenv("GEMINI_OUTPUT_COST_PER_MILLION") or None
    if fallback is None and (a is None or b is None):
        raise ValueError(f"Configure Gemini token rates for {model}")
    rates = (float(a) if a is not None else fallback[0], float(b) if b is not None else fallback[1])
    if any(not math.isfinite(v) or v < 0 for v in rates):
        raise ValueError("Gemini rates must be finite and nonnegative")
    return rates


class GeminiStructuredLLM:
    def __init__(self, *, api_key: str | None = None, prompts_dir: Path | None = None,
                 max_attempts: int = 2) -> None:
        self.api_key = api_key if api_key is not None else os.getenv("GEMINI_API_KEY", "")
        self.prompts_dir = prompts_dir or Path(__file__).resolve().parents[2] / "prompts"
        self.max_attempts = max_attempts
        self.timeout = float(os.getenv("LLM_TIMEOUT_SECONDS", "60"))
        if max_attempts < 1:
            raise ValueError("max_attempts must be positive")

    async def generate(self, *, prompt_name: str, payload: dict[str, object],
                       output_model: type[T], model: str, validate: Callable[[T], None] | None = None) -> T:
        if not self.api_key:
            raise RuntimeError("GEMINI_API_KEY must be configured")
        if not prompt_name.replace("-", "").isalnum():
            raise ValueError("Invalid prompt name")
        prompt = (self.prompts_dir / f"{prompt_name}.v1.txt").read_text(encoding="utf-8")
        rates = gemini_rates(model)
        repair = ""
        last: Exception | None = None
        for _ in range(self.max_attempts):
            started = time.perf_counter()
            incoming = outgoing = cost = None
            try:
                async with genai.Client(api_key=self.api_key, http_options=types.HttpOptions(
                        timeout=round(self.timeout * 1000))).aio as client:
                    response = await client.models.generate_content(model=model,
                        contents=json.dumps(payload, ensure_ascii=False) + repair,
                        config=types.GenerateContentConfig(system_instruction=prompt,
                            response_mime_type="application/json", response_json_schema=output_model.model_json_schema()))
                usage = getattr(response, "usage_metadata", None)
                incoming = getattr(usage, "prompt_token_count", None)
                candidates = getattr(usage, "candidates_token_count", None)
                outgoing = None if candidates is None else candidates + (getattr(usage, "thoughts_token_count", None) or 0)
                if incoming is not None and outgoing is not None:
                    cost = (incoming * rates[0] + outgoing * rates[1]) / 1_000_000
                result = output_model.model_validate_json(response.text or "")
                if validate is not None:
                    validate(result)
                return result
            except Exception as exc:
                last = exc
                repair = "\nReturn corrected JSON matching the schema and source evidence."
            finally:
                log.info("llm_call %s", json.dumps({"model": model, "prompt": f"{prompt_name}.v1",
                    "tokens_in": incoming, "tokens_out": outgoing, "cost": cost,
                    "latency_ms": round((time.perf_counter() - started) * 1000),
                    "request_id": request_id.get()}, separators=(",", ":")))
        raise StructuredOutputError("Gemini failed to produce valid structured output") from last


def scope_provider() -> str:
    provider = os.getenv("LLM_PROVIDER", "anthropic").lower()
    if provider not in {"anthropic", "gemini"}:
        raise ValueError("LLM_PROVIDER must be anthropic or gemini")
    return provider


def scope_model(kind: str, configured: str) -> str:
    if scope_provider() == "anthropic":
        if not configured:
            raise ValueError(f"MODEL_{kind.upper()} must be configured")
        return configured
    default = {"fast": "gemini-3.5-flash-lite", "strong": "gemini-3.6-flash"}[kind]
    return configured if configured.startswith("gemini-") else os.getenv(f"GEMINI_MODEL_{kind.upper()}") or default


def create_llm():
    from app.core.llm import ClaudeStructuredLLM
    return GeminiStructuredLLM() if scope_provider() == "gemini" else ClaudeStructuredLLM()
