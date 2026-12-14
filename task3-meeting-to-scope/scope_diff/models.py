from __future__ import annotations
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field
from app.core.schemas import EstimationPlan, ProjectScope

class DiffItem(BaseModel):
    model_config = ConfigDict(extra="forbid")
    change: Literal["added", "modified", "removed"]
    requirement_id: str
    description: str
    previous_description: str | None = None
    reason: str

class ScopeChangeReport(BaseModel):
    project_id: str
    baseline_version_id: str
    changes: list[DiffItem]
    unresolved_conflicts: list[str] = Field(default_factory=list)
    out_of_scope_quote_extras: list[str] = Field(default_factory=list)
    affected_task_ids: list[str] = Field(default_factory=list)
    baseline_scope: ProjectScope
    revised_scope: ProjectScope
    baseline_assumptions: list[str] = Field(default_factory=list)
    revised_assumptions: list[str] = Field(default_factory=list)
    revised_estimates: EstimationPlan | None = None
