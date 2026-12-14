"""Typed inputs and outputs shared by the transcript pipeline agents."""
from __future__ import annotations

from decimal import Decimal
from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class RequirementStatus(StrEnum):
    CONFIRMED = "confirmed"
    UNCLEAR = "unclear"
    DISPUTED = "disputed"


class Priority(StrEnum):
    MUST = "must"
    SHOULD = "should"
    COULD = "could"


class FeasibilityKind(StrEnum):
    EXISTING_CONFIGURATION = "existing_configuration"
    EXISTING_WITH_LIMITATION = "existing_with_limitation"
    CUSTOM_DEVELOPMENT = "custom_development"
    NEEDS_CLARIFICATION = "needs_clarification"


class TranscriptLine(StrictModel):
    timestamp: str | None = None
    speaker: str
    utterance: str = Field(min_length=1)


class TranscriptSection(StrictModel):
    heading: str
    lines: list[TranscriptLine] = Field(min_length=1)


class TranscriptDocument(StrictModel):
    title: str
    sections: list[TranscriptSection] = Field(min_length=1)


class SourceQuote(StrictModel):
    timestamp: str | None = None
    speaker: str
    quote: str = Field(min_length=1)


class ExtractedRequirement(StrictModel):
    description: str = Field(min_length=1)
    sources: list[SourceQuote] = Field(min_length=1)
    status: RequirementStatus
    priority: Priority
    acceptance_criteria: list[str] = Field(min_length=1)
    dependency_descriptions: list[str] = Field(default_factory=list)


class TranscriptAnalystInput(StrictModel):
    section: TranscriptSection


class TranscriptAnalystOutput(StrictModel):
    requirements: list[ExtractedRequirement]
    open_questions: list[str] = Field(default_factory=list)


class MergeRequirementsInput(StrictModel):
    title: str
    extractions: list[TranscriptAnalystOutput]


class MergedRequirement(StrictModel):
    description: str = Field(min_length=1)
    sources: list[SourceQuote] = Field(min_length=1)
    status: RequirementStatus
    priority: Priority
    acceptance_criteria: list[str] = Field(min_length=1)
    dependencies: list[str] = Field(default_factory=list)


class MergeRequirementsOutput(StrictModel):
    requirements: list[MergedRequirement] = Field(min_length=1)
    questions: list[str] = Field(default_factory=list)


class Requirement(StrictModel):
    id: str = Field(pattern=r"^REQ-[A-F0-9]{10}$")
    description: str
    sources: list[SourceQuote] = Field(min_length=1)
    status: RequirementStatus
    priority: Priority
    acceptance_criteria: list[str] = Field(min_length=1)
    dependencies: list[str] = Field(default_factory=list)


class ProjectScope(StrictModel):
    title: str
    requirements: list[Requirement] = Field(min_length=1)
    questions: list[str] = Field(default_factory=list)


class BrainSource(StrictModel):
    title: str
    url: str
    snippet: str
    relevance: float
    image_url: str | None = None


class BrainQueryResponse(StrictModel):
    answer: str
    status: Literal["answered", "insufficient_evidence"]
    sources: list[BrainSource]
    confidence: float | None
    needs_human: bool
    escalation_id: str | None
    request_id: str


class FeasibilityInput(StrictModel):
    requirement: Requirement
    brain_response: BrainQueryResponse | None


class FeasibilityDecision(StrictModel):
    requirement_id: str
    brain_request_id: str | None = None
    classification: FeasibilityKind
    explanation: str
    limitations: list[str] = Field(default_factory=list)
    sources: list[BrainSource] = Field(default_factory=list)
    needs_human: bool


class FeasibilityOutput(StrictModel):
    decisions: list[FeasibilityDecision]


class ScopeAgentInput(StrictModel):
    project: ProjectScope
    feasibility: FeasibilityOutput


class ScopeTaskDraft(StrictModel):
    title: str = Field(min_length=1)
    description: str = Field(min_length=1)
    requirement_ids: list[str] = Field(min_length=1)
    dependencies: list[str] = Field(default_factory=list)
    acceptance_criteria: list[str] = Field(min_length=1)


class ScopeAgentOutput(StrictModel):
    summary: str
    tasks: list[ScopeTaskDraft] = Field(min_length=1)
    assumptions: list[str] = Field(default_factory=list)
    out_of_scope: list[str] = Field(default_factory=list)
    open_questions: list[str] = Field(default_factory=list)


class ScopeTask(StrictModel):
    task_id: str = Field(pattern=r"^TASK-[0-9]{3}$")
    title: str
    description: str
    requirement_ids: list[str]
    dependencies: list[str]
    acceptance_criteria: list[str]


class ScopePlan(StrictModel):
    summary: str
    tasks: list[ScopeTask]
    assumptions: list[str]
    out_of_scope: list[str]
    open_questions: list[str]


class EstimationInput(StrictModel):
    scope: ScopePlan
    hourly_rate: Decimal = Field(gt=0)
    currency: str = Field(min_length=3, max_length=3, pattern=r"^[A-Z]{3}$")


class TaskEstimate(StrictModel):
    task_id: str
    hours_low: Decimal = Field(ge=0)
    hours_likely: Decimal = Field(ge=0)
    hours_high: Decimal = Field(ge=0)
    assumptions: list[str] = Field(min_length=1)

    @model_validator(mode="after")
    def ordered_range(self) -> TaskEstimate:
        if not self.hours_low <= self.hours_likely <= self.hours_high:
            raise ValueError("Estimate hours must satisfy low <= likely <= high")
        return self


class EstimationAgentOutput(StrictModel):
    tasks: list[TaskEstimate] = Field(min_length=1)
    shared_assumptions: list[str] = Field(default_factory=list)


class EstimateSummary(StrictModel):
    currency: str
    hourly_rate: Decimal
    hours_low: Decimal
    hours_likely: Decimal
    hours_high: Decimal
    cost_low: Decimal
    cost_likely: Decimal
    cost_high: Decimal
    note: str = "Planning estimate only; not an approved quote."


class EstimationPlan(StrictModel):
    tasks: list[TaskEstimate]
    shared_assumptions: list[str]
    summary: EstimateSummary


class ProposalInput(StrictModel):
    project: ProjectScope
    scope: ScopePlan
    estimates: EstimationPlan


class ProposalAgentOutput(StrictModel):
    executive_summary: str
    value_statement: str
    delivery_approach: list[str] = Field(min_length=1)
    client_responsibilities: list[str] = Field(default_factory=list)
    next_steps: list[str] = Field(min_length=1)


class Proposal(StrictModel):
    title: str
    executive_summary: str
    value_statement: str
    delivery_approach: list[str]
    client_responsibilities: list[str]
    next_steps: list[str]
    estimate: EstimateSummary
    assumptions: list[str]
    exclusions: list[str]


class PipelineOutput(StrictModel):
    request_id: str | None = None
    project: ProjectScope
    feasibility: FeasibilityOutput
    scope: ScopePlan
    estimates: EstimationPlan
    proposal: Proposal
