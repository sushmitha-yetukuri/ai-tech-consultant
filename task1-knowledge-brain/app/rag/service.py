"""Evidence retrieval, grounded response construction, and abstention escalation."""
from __future__ import annotations

from typing import Protocol

from app.escalation.service import EscalationService, evidence_dicts
from app.models import QueryResponse, Source
from app.rag.answerer import ClaudeAnswerer
from app.rag.schemas import GroundedAnswer


class Retriever(Protocol):
    async def search(self, query: str, mode: str = "hybrid", top_k: int = 5) -> list: ...


class Answerer(Protocol):
    async def answer(self, question: str, evidence: list) -> GroundedAnswer: ...


class QueryService:
    def __init__(self, retriever: Retriever, answerer: Answerer,
                 escalations: EscalationService) -> None:
        self.retriever, self.answerer, self.escalations = retriever, answerer, escalations

    async def query(self, question: str, top_k: int, request_id: str) -> QueryResponse:
        evidence = await self.retriever.search(question, mode="hybrid", top_k=top_k)
        if evidence:
            answer = await self.answerer.answer(question, evidence)
        else:
            answer = GroundedAnswer(status="insufficient_evidence", answer="I don't know based on the available sources.")
        cited = [evidence[index] for index in answer.source_ids if 0 <= index < len(evidence)]
        insufficient = answer.status == "insufficient_evidence" or not cited
        escalation_id: str | None = None
        if insufficient:
            escalation = await self.escalations.create(question, evidence_dicts(evidence))
            escalation_id = escalation.id
            response_text = answer.answer if answer.status == "insufficient_evidence" else "I don't know based on the available sources."
            sources = [Source(title=item.title, url=item.url, snippet=item.snippet,
                              relevance=item.relevance, image_url=item.image_url) for item in cited]
            return QueryResponse(answer=response_text, status="insufficient_evidence", sources=sources,
                                 confidence=None, needs_human=True, escalation_id=escalation_id,
                                 request_id=request_id)
        sources = [Source(title=item.title, url=item.url, snippet=item.snippet,
                          relevance=item.relevance, image_url=item.image_url) for item in cited]
        return QueryResponse(answer=answer.answer, status="answered", sources=sources,
                             confidence=None, needs_human=False, escalation_id=None,
                             request_id=request_id)
