"""Structured output contracts."""
from __future__ import annotations

import json
import logging
import os
import time
from pathlib import Path
from typing import Callable, Protocol, TypeVar

import httpx
from pydantic import BaseModel, ValidationError
from app.core.request_context import request_id

log = logging.getLogger("scope.llm")
OutputModel = TypeVar("OutputModel", bound=BaseModel)


class StructuredLLM(Protocol):
    async def generate(self, *, prompt_name: str, payload: dict[str, object],
                       output_model: type[OutputModel], model: str,
                       validate: Callable[[OutputModel], None] | None = None) -> OutputModel: ...


class StructuredOutputError(RuntimeError):
    """Raised after all model output validation attempts fail."""


