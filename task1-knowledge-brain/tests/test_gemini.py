from datetime import date
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from app.gemini import GeminiEmbeddingProvider, gemini_rates
from app.provider_config import embedding_dimensions, llm_provider, selected_model
from retrieval.index import build_indexer


class AsyncClient:
    def __init__(self, models):
        self.models = models

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return None


@pytest.mark.asyncio
async def test_gemini_embedding_switch_task_type_and_normalization(monkeypatch):
    monkeypatch.setenv("EMBEDDING_PROVIDER", "gemini")
    monkeypatch.setenv("GEMINI_API_KEY", "test")
    monkeypatch.setenv("EMBEDDING_DIMENSIONS", "8")
    embed = AsyncMock(return_value=SimpleNamespace(embeddings=[SimpleNamespace(values=[3., 4.] + [0.] * 6)]))
    client = SimpleNamespace(aio=AsyncClient(SimpleNamespace(embed_content=embed)))
    with patch("app.gemini.genai.Client", return_value=client):
        provider = build_indexer(None).embeddings
        assert isinstance(provider, GeminiEmbeddingProvider)
        values = await provider.embed("query", task_type="RETRIEVAL_QUERY")
        assert values[:2] == pytest.approx([0.6, 0.8])
        assert embed.await_args.kwargs["config"].task_type == "RETRIEVAL_QUERY"
        assert embed.await_args.kwargs["config"].output_dimensionality == 8
        await provider.embed("document")
        assert embed.await_args.kwargs["config"].task_type == "RETRIEVAL_DOCUMENT"


def test_provider_selection_and_rates(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "gemini")
    monkeypatch.delenv("GEMINI_MODEL_FAST", raising=False)
    monkeypatch.delenv("GEMINI_INPUT_COST_PER_MILLION", raising=False)
    monkeypatch.delenv("GEMINI_OUTPUT_COST_PER_MILLION", raising=False)
    assert llm_provider() == "gemini"
    assert selected_model("fast", "claude-test") == "gemini-3.5-flash-lite"
    assert gemini_rates("gemini-3.6-flash", date(2026, 12, 31)) == (0.75, 3.75)
    assert gemini_rates("gemini-3.6-flash", date(2027, 1, 1)) == (1.50, 7.50)
    monkeypatch.setenv("LLM_PROVIDER", "anthropic")
    assert selected_model("strong", "claude-test") == "claude-test"
    monkeypatch.setenv("EMBEDDING_DIMENSIONS", "1024")
    assert embedding_dimensions() == 1024


@pytest.mark.asyncio
async def test_gemini_answer_uses_existing_citation_validation(monkeypatch):
    from app.rag.answerer import GeminiAnswerer, AnswerGenerationError
    from app.rag.schemas import GroundedAnswer
    from retrieval.index import SearchResult
    generate = AsyncMock(return_value='{"status":"answered","answer":"test","source_ids":[9]}')
    monkeypatch.setattr("app.gemini.generate", generate)
    answerer = GeminiAnswerer(api_key="test", model="gemini-3.6-flash", database=None)
    with pytest.raises(AnswerGenerationError):
        await answerer.answer("question", [SearchResult("Title", "https://example.test", "text", 1.0)])
    assert generate.await_count == 2
