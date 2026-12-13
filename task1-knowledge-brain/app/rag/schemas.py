"""Validated model output for grounded Brain answers."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


class GroundedAnswer(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: Literal["answered", "insufficient_evidence"]
    answer: str = Field(min_length=1, max_length=8000)
    source_ids: list[int] = Field(default_factory=list, max_length=20)

    @field_validator("source_ids")
    @classmethod
    def unique_source_ids(cls, value: list[int]) -> list[int]:
        if len(value) != len(set(value)):
            raise ValueError("source_ids must be unique")
        return value
