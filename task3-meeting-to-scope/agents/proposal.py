from __future__ import annotations
from app.core.llm import StructuredLLM
from app.core.schemas import Proposal, ProposalAgentOutput, ProposalInput

class ProposalAgent:
    def __init__(self, llm: StructuredLLM, model: str) -> None: self.llm, self.model = llm, model
    async def run(self, payload: ProposalInput) -> Proposal:
        result = await self.llm.generate(prompt_name="proposal", payload=payload.model_dump(mode="json"), output_model=ProposalAgentOutput, model=self.model)
        return Proposal(title=payload.project.title, **result.model_dump(), estimate=payload.estimates.summary, assumptions=payload.scope.assumptions, exclusions=payload.scope.out_of_scope)
