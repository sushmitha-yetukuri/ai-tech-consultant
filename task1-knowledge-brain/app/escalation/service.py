"""Persistence and indexing for escalations and reviewed expert answers."""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.rag.answerer import ResultLike
from retrieval.index import ArticleIndexer, _pool, _vector_literal

EVAL_CASES_PATH = Path(__file__).with_name("eval_cases.jsonl")


class EscalationCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question: str = Field(min_length=1, max_length=2000)
    evidence: list[dict[str, Any]] = Field(default_factory=list, max_length=20)


class EscalationResolve(BaseModel):
    model_config = ConfigDict(extra="forbid")

    answer: str = Field(min_length=1, max_length=8000)


class EscalationView(BaseModel):
    id: str
    question: str
    evidence: list[dict[str, Any]]
    status: str
    created_at: datetime
    version: int | None = None


class EscalationNotFound(Exception):
    pass


class EscalationConflict(Exception):
    pass


class EscalationService:
    def __init__(self, database: object, indexer: ArticleIndexer) -> None:
        self.database, self.indexer = database, indexer

    async def create(self, question: str, evidence: list[dict[str, Any]]) -> EscalationView:
        async with _pool(self.database).acquire() as conn:
            row = await conn.fetchrow("""INSERT INTO escalations(question, evidence)
                VALUES($1,$2::jsonb) RETURNING id, question, evidence, status, created_at""",
                question, json.dumps(evidence, ensure_ascii=False))
        return _view(row)

    async def list(self, status: str = "open") -> list[EscalationView]:
        async with _pool(self.database).acquire() as conn:
            rows = await conn.fetch("""SELECT e.id, e.question, e.evidence, e.status, e.created_at,
                (SELECT max(k.version) FROM expert_knowledge k WHERE k.escalation_id=e.id) AS version
                FROM escalations e WHERE e.status=$1 ORDER BY e.created_at""", status)
        return [_view(row) for row in rows]

    async def resolve(self, escalation_id: UUID, answer: str) -> EscalationView:
        pool = _pool(self.database)
        async with pool.acquire() as conn:
            async with conn.transaction():
                escalation = await conn.fetchrow("SELECT id, question, evidence, status, created_at FROM escalations WHERE id=$1 FOR UPDATE", escalation_id)
                if escalation is None:
                    raise EscalationNotFound(str(escalation_id))
                if escalation["status"] != "open":
                    raise EscalationConflict(str(escalation_id))
                version = int(await conn.fetchval("SELECT COALESCE(MAX(version),0)+1 FROM expert_knowledge WHERE escalation_id=$1", escalation_id))
                vector = await self.indexer.embeddings.embed(
                    f"Expert question: {escalation['question']}\nReviewed expert answer: {answer}")
                if len(vector) != self.indexer.embeddings.dimensions:
                    raise ValueError("embedding provider returned an unexpected vector size")
                await conn.execute("INSERT INTO expert_knowledge(escalation_id, answer, version, approved) VALUES($1,$2,$3,TRUE)",
                                   escalation_id, answer, version)
                await conn.execute("UPDATE escalations SET status='resolved', expert_answer=$2, resolved_at=now() WHERE id=$1",
                                   escalation_id, answer)
                page_url = f"expert://{escalation_id}/v{version}"
                await conn.execute("""INSERT INTO pages(url, content_hash, status, active)
                    VALUES($1,$2,'done',TRUE) ON CONFLICT(url) DO UPDATE SET active=TRUE,
                    status='done', content_hash=EXCLUDED.content_hash, updated_at=now()""",
                    page_url, f"expert-{escalation_id}-{version}")
                await conn.execute("""INSERT INTO chunks(page_url, heading, text, kind, embedding, active)
                    VALUES($1,$2,$3,'text',$4::vector,TRUE)""", page_url,
                    f"Reviewed expert answer: {escalation['question']}", answer, _vector_literal(vector))
                view = _view({**dict(escalation), "status": "resolved", "version": version})
        case = {"question": escalation["question"], "expected_answer": answer,
                "expected_status": "answered", "source": "reviewed_expert_answer",
                "escalation_id": str(escalation_id), "created_at": datetime.now(timezone.utc).isoformat()}
        with EVAL_CASES_PATH.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(case, ensure_ascii=False) + "\n")
        return view


def evidence_dicts(results: list[ResultLike]) -> list[dict[str, Any]]:
    return [{"title": item.title, "url": item.url, "snippet": item.snippet,
             "relevance": item.relevance, "image_url": item.image_url} for item in results]


def _view(row: Any) -> EscalationView:
    evidence = row["evidence"] or []
    if isinstance(evidence, str):
        evidence = json.loads(evidence)
    return EscalationView(id=str(row["id"]), question=row["question"], evidence=evidence,
                          status=row["status"], created_at=row["created_at"],
                          version=row.get("version") if hasattr(row, "get") else None)
