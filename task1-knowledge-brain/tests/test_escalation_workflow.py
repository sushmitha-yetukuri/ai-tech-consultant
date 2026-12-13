from __future__ import annotations

import uuid

import pytest

from app.escalation import service as escalation_module
from app.escalation.service import EscalationConflict, EscalationService
from retrieval.index import ArticleIndexer


class TestEmbeddingProvider:
    dimensions = 8

    async def embed(self, text: str) -> list[float]:
        return [0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8]


@pytest.mark.anyio
async def test_expert_resolution_is_approved_versioned_and_searchable(postgres_db, monkeypatch, tmp_path):
    case_file = tmp_path / "cases.jsonl"
    monkeypatch.setattr(escalation_module, "EVAL_CASES_PATH", case_file)
    indexer = ArticleIndexer(postgres_db, TestEmbeddingProvider())
    service = EscalationService(postgres_db, indexer)
    escalation = await service.create("Does export include archived records?", [])

    assert [item.id for item in await service.list("open")] == [escalation.id]
    resolved = await service.resolve(escalation.id, "Archived records are excluded from export.")
    assert resolved.status == "resolved" and resolved.version == 1
    assert await service.list("open") == []
    with pytest.raises(EscalationConflict):
        await service.resolve(escalation.id, "A second resolution must not overwrite history.")

    async with postgres_db.pool.acquire() as conn:
        expert = await conn.fetchrow("SELECT answer, version, approved FROM expert_knowledge WHERE escalation_id=$1", uuid.UUID(escalation.id))
        assert expert["version"] == 1 and expert["approved"] is True
        assert expert["answer"] == "Archived records are excluded from export."
    found = await indexer.search("archived records export", mode="keyword", top_k=5)
    assert any("excluded from export" in item.snippet for item in found)
    assert case_file.exists() and '"expected_status": "answered"' in case_file.read_text(encoding="utf-8")
