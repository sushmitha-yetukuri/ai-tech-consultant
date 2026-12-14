from __future__ import annotations
from app.core.llm import StructuredLLM
from app.core.schemas import TranscriptAnalystInput, TranscriptAnalystOutput, TranscriptDocument
from app.core.transcripts import quote_is_present

class TranscriptAnalyst:
    def __init__(self, llm: StructuredLLM, model: str) -> None:
        self.llm, self.model = llm, model
    async def run(self, payload: TranscriptAnalystInput) -> TranscriptAnalystOutput:
        def validate(output: TranscriptAnalystOutput) -> None:
            doc = TranscriptDocument(title=payload.section.heading, sections=[payload.section])
            if any(not quote_is_present(doc, q.timestamp, q.quote) for req in output.requirements for q in req.sources):
                raise ValueError("Analyst citation absent from section")
        return await self.llm.generate(prompt_name="transcript-analyst", payload=payload.model_dump(mode="json"), output_model=TranscriptAnalystOutput, model=self.model, validate=validate)
