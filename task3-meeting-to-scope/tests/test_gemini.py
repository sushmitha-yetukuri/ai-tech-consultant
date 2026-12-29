from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from pydantic import BaseModel

from app.core.gemini import GeminiStructuredLLM, create_llm, scope_model


class Result(BaseModel):
    answer: str


class AsyncClient:
    def __init__(self, models):
        self.models = models

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return None


@pytest.mark.asyncio
async def test_gemini_switch_and_structured_retry(monkeypatch, tmp_path):
    monkeypatch.setenv("LLM_PROVIDER", "gemini")
    monkeypatch.setenv("GEMINI_API_KEY", "test")
    monkeypatch.delenv("GEMINI_MODEL_STRONG", raising=False)
    monkeypatch.delenv("GEMINI_INPUT_COST_PER_MILLION", raising=False)
    monkeypatch.delenv("GEMINI_OUTPUT_COST_PER_MILLION", raising=False)
    assert isinstance(create_llm(), GeminiStructuredLLM)
    assert scope_model("strong", "claude-test") == "gemini-3.6-flash"
    (tmp_path / "test.v1.txt").write_text("Return JSON", encoding="utf-8")
    generate = AsyncMock(side_effect=[SimpleNamespace(text="invalid"), SimpleNamespace(text='{"answer":"ok"}')])
    client = SimpleNamespace(aio=AsyncClient(SimpleNamespace(generate_content=generate)))
    with patch("app.core.gemini.genai.Client", return_value=client):
        result = await GeminiStructuredLLM(prompts_dir=tmp_path).generate(prompt_name="test", payload={},
            output_model=Result, model="gemini-3.6-flash")
    assert result.answer == "ok"
    assert generate.await_count == 2
    assert generate.await_args.kwargs["config"].response_mime_type == "application/json"
