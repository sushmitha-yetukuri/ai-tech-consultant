from __future__ import annotations
from decimal import Decimal
from typing import Any
import pytest
from pydantic import BaseModel
from app.core.schemas import (BrainQueryResponse, BrainSource, EstimationAgentOutput, EstimationInput,
    EstimationPlan, FeasibilityDecision, FeasibilityKind, Requirement, RequirementStatus, Priority,
    ScopePlan, ScopeTask, TaskEstimate)
from agents.estimation import EstimationAgent
from agents.feasibility import FeasibilityAgent
from app.core.brain import HttpBrainClient

class FakeLLM:
    async def generate(self, *, prompt_name: str, payload: dict[str, object], output_model: type[BaseModel], model: str, validate: Any = None) -> Any:
        assert model
        if output_model is FeasibilityDecision:
            req = payload["requirement"]
            value = FeasibilityDecision(requirement_id=req["id"], brain_request_id=payload["brain_response"]["request_id"], classification=FeasibilityKind.EXISTING_WITH_LIMITATION, explanation="Evidence documents current behavior.", limitations=["Region needs checking"], sources=[BrainSource(title="Guide", url="https://example.test", snippet="Evidence", relevance=.8)], needs_human=False)
        elif output_model is EstimationAgentOutput:
            value = EstimationAgentOutput(tasks=[TaskEstimate(task_id="TASK-001", hours_low=Decimal("2"), hours_likely=Decimal("3"), hours_high=Decimal("5"), assumptions=["Catalog export is available."])])
        else: raise AssertionError(output_model)
        if validate: validate(value)
        return value

class Brain:
    def __init__(self, response: BrainQueryResponse | None) -> None: self.response, self.questions, self.request_ids = response, [], []
    async def query(self, question: str, request_id: str | None = None) -> BrainQueryResponse | None:
        self.questions.append(question); self.request_ids.append(request_id)
        return self.response

@pytest.fixture
def requirement() -> Requirement:
    return Requirement(id="REQ-0123456789", description="Filter the catalog by size", sources=[{"timestamp":"00:01:03", "speaker":"Maya", "quote":"Filter by size"}], status=RequirementStatus.CONFIRMED, priority=Priority.MUST, acceptance_criteria=["Size filter is available."])

@pytest.mark.asyncio
async def test_missing_brain_evidence_means_needs_clarification(requirement: Requirement) -> None:
    brain = Brain(None)
    result = await FeasibilityAgent(brain, FakeLLM(), "model-test").run([requirement], "scope-trace-11")
    assert brain.questions == [requirement.description]
    assert brain.request_ids == ["scope-trace-11"]
    assert result.decisions[0].classification == FeasibilityKind.NEEDS_CLARIFICATION
    assert result.decisions[0].needs_human
    assert result.decisions[0].brain_request_id == "scope-trace-11"

@pytest.mark.asyncio
async def test_brain_is_queried_over_client_and_evidence_is_typed(requirement: Requirement) -> None:
    response = BrainQueryResponse(answer="Current filter guide", status="answered", sources=[BrainSource(title="Guide", url="https://example.test", snippet="Size filter", relevance=.9)], confidence=None, needs_human=False, escalation_id=None, request_id="req-1")
    brain = Brain(response)
    result = await FeasibilityAgent(brain, FakeLLM(), "model-test").run([requirement], "scope-trace-12")
    assert result.decisions[0].classification == FeasibilityKind.EXISTING_WITH_LIMITATION
    assert result.decisions[0].sources[0].title == "Guide"
    assert result.decisions[0].brain_request_id == response.request_id

@pytest.mark.asyncio
async def test_http_brain_sends_request_id_and_retains_brain_response_id() -> None:
    import httpx
    def respond(request: httpx.Request) -> httpx.Response:
        assert request.headers["x-request-id"] == "scope-trace-13"
        return httpx.Response(200, json={"answer":"Evidence", "status":"answered",
            "sources":[{"title":"Guide", "url":"https://example.test", "snippet":"Evidence", "relevance":0.9}],
            "confidence":None, "needs_human":False, "escalation_id":None, "request_id":"scope-trace-13"})
    client = HttpBrainClient(base_url="http://brain.test", transport=httpx.MockTransport(respond))
    result = await client.query("Can filters be configured?", request_id="scope-trace-13")
    assert result is not None and result.request_id == "scope-trace-13"

@pytest.mark.asyncio
async def test_estimation_totals_are_computed_and_nonbinding() -> None:
    scope = ScopePlan(summary="Search", tasks=[ScopeTask(task_id="TASK-001", title="Filter", description="Implement size filter", requirement_ids=["REQ-0123456789"], dependencies=[], acceptance_criteria=["Filter applies"])], assumptions=[], out_of_scope=[], open_questions=[])
    result = await EstimationAgent(FakeLLM(), "model-test").run(EstimationInput(scope=scope, hourly_rate=Decimal("125"), currency="USD"))
    assert result.summary.cost_likely == Decimal("375")
    assert result.summary.note == "Planning estimate only; not an approved quote."
