from __future__ import annotations

from dataclasses import dataclass
from contextlib import asynccontextmanager
import json

import httpx
import pytest

from app.rag.answerer import ClaudeAnswerer
from app.rag.schemas import GroundedAnswer
from app.rag.service import QueryService


@dataclass
class Result:
    title: str = "Privacy settings"
    url: str = "https://example.test/privacy"
    snippet: str = "Choose Private to hide the profile from public search."
    relevance: float = 0.8
    image_url: str | None = None


class Retriever:
    def __init__(self, results):
        self.results = results
        self.calls = []

    async def search(self, query, mode="hybrid", top_k=5):
        self.calls.append((query, mode, top_k))
        return self.results[:top_k]


class Answerer:
    def __init__(self, result):
        self.result = result
        self.calls = []

    async def answer(self, question, evidence):
        self.calls.append((question, evidence))
        return self.result


class Escalations:
    def __init__(self):
        self.created = []

    async def create(self, question, evidence):
        item = type("Escalation", (), {"id": "case-1"})()
        self.created.append((question, evidence))
        return item


@pytest.mark.anyio
async def test_supported_question_uses_only_cited_retrieval_evidence(anyio_backend):
    result = Result()
    retriever, answerer, escalations = Retriever([result]), Answerer(
        GroundedAnswer(status="answered", answer="Choose Private.", source_ids=[0])), Escalations()
    service = QueryService(retriever, answerer, escalations)

    response = await service.query("How do I hide my profile?", 4, "req-1")

    assert response.status == "answered" and response.confidence is None
    assert response.sources[0].url == result.url
    assert response.request_id == "req-1" and not response.needs_human
    assert not escalations.created
    assert retriever.calls == [("How do I hide my profile?", "hybrid", 4)]


@pytest.mark.anyio
async def test_unsupported_question_creates_escalation(anyio_backend):
    evidence = Result()
    retriever, answerer, escalations = Retriever([evidence]), Answerer(
        GroundedAnswer(status="insufficient_evidence", answer="I don't know from this source.")), Escalations()
    service = QueryService(retriever, answerer, escalations)

    response = await service.query("Can I export archived accounts?", 5, "req-2")

    assert response.status == "insufficient_evidence" and response.needs_human
    assert response.escalation_id == "case-1"
    assert escalations.created[0][0] == "Can I export archived accounts?"
    assert escalations.created[0][1][0]["url"] == evidence.url


def test_answer_schema_rejects_duplicate_citations():
    with pytest.raises(ValueError, match="unique"):
        GroundedAnswer(status="answered", answer="Answer", source_ids=[0, 0])


class LogConnection:
    def __init__(self):
        self.rows = []

    async def execute(self, sql, *args):
        self.rows.append(args)


class LogPool:
    def __init__(self):
        self.connection = LogConnection()

    @asynccontextmanager
    async def acquire(self):
        yield self.connection


@pytest.mark.anyio
async def test_claude_retries_invalid_json_and_logs_each_call(anyio_backend, monkeypatch):
    monkeypatch.setenv("CLAUDE_INPUT_COST_PER_MILLION", "3.0")
    monkeypatch.setenv("CLAUDE_OUTPUT_COST_PER_MILLION", "15.0")
    calls = []
    outputs = ["not-json", json.dumps({"status": "answered", "answer": "Choose Private.", "source_ids": [0]})]

    def respond(request):
        calls.append(json.loads(request.content))
        return httpx.Response(200, json={"content": [{"type": "text", "text": outputs.pop(0)}],
            "usage": {"input_tokens": 10, "output_tokens": 4}})

    pool = LogPool()
    answerer = ClaudeAnswerer(api_key="test", model="configured-model", database=pool,
                              transport=httpx.MockTransport(respond))
    result = await answerer.answer("How can I hide my profile?", [Result()])

    assert result.status == "answered" and result.source_ids == [0]
    assert len(calls) == 2 and "Return only a valid JSON object" in calls[1]["messages"][-1]["content"]
    assert len(pool.connection.rows) == 2
    assert all(row[0] == "query_answer" and row[1] == "configured-model" for row in pool.connection.rows)
    assert all(row[2:5] == (10, 4, 0.00009) for row in pool.connection.rows)
    assert all(row[5] >= 0 for row in pool.connection.rows)
