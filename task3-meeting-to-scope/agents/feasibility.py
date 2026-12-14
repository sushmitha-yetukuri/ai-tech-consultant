from __future__ import annotations
from app.core.brain import BrainClient
from app.core.llm import StructuredLLM
from app.core.schemas import FeasibilityDecision, FeasibilityInput, FeasibilityKind, FeasibilityOutput, Requirement

class FeasibilityAgent:
    def __init__(self, brain: BrainClient, llm: StructuredLLM, model: str) -> None:
        self.brain, self.llm, self.model = brain, llm, model
    async def run(self, requirements: list[Requirement], request_id: str) -> FeasibilityOutput:
        decisions: list[FeasibilityDecision] = []
        for requirement in requirements:
            response = await self.brain.query(requirement.description, request_id)
            if response is None or response.status != "answered" or response.needs_human or not response.sources:
                decisions.append(FeasibilityDecision(requirement_id=requirement.id, brain_request_id=response.request_id if response else request_id, classification=FeasibilityKind.NEEDS_CLARIFICATION, explanation="The Brain returned no usable evidence; product feasibility remains unverified.", needs_human=True))
                continue
            payload = FeasibilityInput(requirement=requirement, brain_response=response)
            def validate(item: FeasibilityDecision) -> None:
                if item.requirement_id != requirement.id: raise ValueError("Requirement ID mismatch")
            decision = await self.llm.generate(prompt_name="feasibility", payload=payload.model_dump(mode="json"), output_model=FeasibilityDecision, model=self.model, validate=validate)
            decisions.append(decision.model_copy(update={"brain_request_id": response.request_id}))
        return FeasibilityOutput(decisions=decisions)
