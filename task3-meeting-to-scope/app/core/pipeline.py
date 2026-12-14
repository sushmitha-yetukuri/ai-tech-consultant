from __future__ import annotations
import hashlib
from uuid import uuid4
from decimal import Decimal
from pathlib import Path
from app.core.brain import BrainClient
from app.core.llm import StructuredLLM
from app.core.schemas import (EstimationInput, MergeRequirementsInput, PipelineOutput, ProjectScope,
    ProposalInput, ScopeAgentInput, TranscriptAnalystInput, Requirement)
from app.core.transcripts import TranscriptLoader
from agents.transcript_analyst import TranscriptAnalyst
from agents.requirements_merge import RequirementsMerger
from agents.feasibility import FeasibilityAgent
from agents.scope import ScopeAgent
from agents.estimation import EstimationAgent
from agents.proposal import ProposalAgent

class ScopePipeline:
    def __init__(self, llm: StructuredLLM, brain: BrainClient, *, model_fast: str, model_strong: str, hourly_rate: Decimal, currency: str) -> None:
        self.llm, self.brain, self.fast, self.strong = llm, brain, model_fast, model_strong
        self.rate, self.currency = hourly_rate, currency
    async def run(self, transcript: Path, request_id: str | None = None) -> PipelineOutput:
        correlation_id = request_id or uuid4().hex
        document = TranscriptLoader().load(transcript)
        analyst = TranscriptAnalyst(self.llm, self.fast)
        extracted = [await analyst.run(TranscriptAnalystInput(section=s)) for s in document.sections]
        merged = await RequirementsMerger(self.llm, self.strong).run(MergeRequirementsInput(title=document.title, extractions=extracted), document)
        requirements: list[Requirement] = []
        for item in merged.requirements:
            seed = '|'.join(f'{s.timestamp}:{s.speaker}:{s.quote}' for s in item.sources)
            rid = hashlib.sha256(seed.encode('utf-8')).hexdigest()[:10].upper()
            requirements.append(Requirement(id=f'REQ-{rid}', **item.model_dump()))
        project = ProjectScope(title=document.title, requirements=requirements, questions=merged.questions)
        feasibility = await FeasibilityAgent(self.brain, self.llm, self.strong).run(requirements, correlation_id)
        scope = await ScopeAgent(self.llm, self.strong).run(ScopeAgentInput(project=project, feasibility=feasibility))
        estimates = await EstimationAgent(self.llm, self.strong).run(EstimationInput(scope=scope, hourly_rate=self.rate, currency=self.currency))
        proposal = await ProposalAgent(self.llm, self.strong).run(ProposalInput(project=project, scope=scope, estimates=estimates))
        return PipelineOutput(request_id=correlation_id, project=project, feasibility=feasibility,
                              scope=scope, estimates=estimates, proposal=proposal)
