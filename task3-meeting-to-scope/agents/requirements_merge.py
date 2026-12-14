from __future__ import annotations
from app.core.llm import StructuredLLM
from app.core.schemas import MergeRequirementsInput, MergeRequirementsOutput, TranscriptDocument
from app.core.transcripts import quote_is_present

class RequirementsMerger:
    def __init__(self, llm: StructuredLLM, model: str) -> None:
        self.llm, self.model = llm, model
    async def run(self, payload: MergeRequirementsInput, document: TranscriptDocument) -> MergeRequirementsOutput:
        def validate(output: MergeRequirementsOutput) -> None:
            if any(not quote_is_present(document, q.timestamp, q.quote) for req in output.requirements for q in req.sources):
                raise ValueError("Merged citation absent from transcript")
        return await self.llm.generate(prompt_name="requirements-merge", payload=payload.model_dump(mode="json"), output_model=MergeRequirementsOutput, model=self.model, validate=validate)
