from __future__ import annotations
from pathlib import Path
import asyncio
from app.core.schemas import (EstimationAgentOutput, ExtractedRequirement, MergeRequirementsOutput,
    Priority, RequirementStatus, ScopeAgentOutput, ScopeTaskDraft, TranscriptAnalystOutput,
    ProposalAgentOutput, TaskEstimate)
from app.core.transcripts import TranscriptLoader
from app.core.pipeline import ScopePipeline
from app.core.schemas import BrainQueryResponse, BrainSource
from decimal import Decimal

class FakeBrain:
    def __init__(self) -> None: self.request_ids: list[str | None] = []
    async def query(self, question: str, request_id: str | None = None) -> BrainQueryResponse:
        self.request_ids.append(request_id)
        return BrainQueryResponse(answer="No catalog documentation available", status="insufficient_evidence", sources=[], confidence=None, needs_human=True, escalation_id="esc-1", request_id=request_id or "r-1")

class FakeLLM:
    async def generate(self, *, prompt_name, payload, output_model, model, validate=None):
        section = payload.get("section")
        if output_model is TranscriptAnalystOutput:
            line = section["lines"][0]
            value = TranscriptAnalystOutput(requirements=[ExtractedRequirement(description="Catalog search supports SKU", sources=[{"timestamp":line["timestamp"],"speaker":line["speaker"],"quote":line["utterance"]}], status=RequirementStatus.CONFIRMED, priority=Priority.MUST, acceptance_criteria=["A SKU search returns matching products."])])
        elif output_model is MergeRequirementsOutput:
            item = payload["extractions"][0]["requirements"][0]
            value = MergeRequirementsOutput(requirements=[{"description": item["description"], "sources": item["sources"], "status": item["status"], "priority": item["priority"], "acceptance_criteria": item["acceptance_criteria"], "dependencies": []}], questions=[])
        elif output_model is ScopeAgentOutput:
            req_id = payload["project"]["requirements"][0]["id"]
            value = ScopeAgentOutput(summary="Deliver catalog search", tasks=[ScopeTaskDraft(title="Implement search", description="Build SKU search", requirement_ids=[req_id], dependencies=[], acceptance_criteria=["SKU matches appear."])])
        elif output_model is EstimationAgentOutput:
            value = EstimationAgentOutput(tasks=[TaskEstimate(task_id="TASK-001", hours_low=1, hours_likely=2, hours_high=4, assumptions=["Search API is available."])])
        elif output_model is ProposalAgentOutput:
            value = ProposalAgentOutput(executive_summary="A search improvement proposal.", value_statement="Help customers find products.", delivery_approach=["Implement and review"], next_steps=["Confirm acceptance criteria"])
        else: raise AssertionError(output_model)
        if validate: validate(value)
        return value

def test_pipeline_meeting_a_produces_scope_estimates_and_proposal(tmp_path: Path) -> None:
    source = Path("transcripts/a.txt")
    brain = FakeBrain()
    pipeline = ScopePipeline(FakeLLM(), brain, model_fast="fake-fast", model_strong="fake-strong", hourly_rate=Decimal("100"), currency="USD")
    result = asyncio.run(pipeline.run(source, request_id="scope-trace-14"))
    repeated = asyncio.run(pipeline.run(source, request_id="scope-trace-15"))
    assert result.request_id == "scope-trace-14"
    assert brain.request_ids and set(brain.request_ids) == {"scope-trace-14", "scope-trace-15"}
    assert result.project.requirements[0].id.startswith("REQ-")
    assert repeated.project.requirements[0].id == result.project.requirements[0].id
    assert result.scope.tasks[0].task_id == "TASK-001"
    assert result.estimates.summary.hours_high > 0
    assert "not an approved quote" in result.proposal.estimate.note
    assert result.feasibility.decisions[0].needs_human
