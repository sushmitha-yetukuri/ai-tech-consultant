import pytest
from pydantic import ValidationError

from app.models import QueryRequest, QueryResponse, Source


def test_request_accepts_minimal_and_top_k():
    assert QueryRequest(question="How do I issue a refund?").top_k is None
    assert QueryRequest(question="x", top_k=5).top_k == 5


@pytest.mark.parametrize("bad", [{"question": ""}, {"question": "x", "top_k": 0},
                                 {"question": "x", "top_k": 21}, {"question": "x" * 2001},
                                 {"question": "x", "unknown": 1}, {}])
def test_request_rejects_bad_input(bad):
    with pytest.raises(ValidationError):
        QueryRequest(**bad)


def test_response_contract_fields():
    r = QueryResponse(
        answer="Go to Settings.", status="answered", needs_human=False, request_id="r1",
        sources=[Source(title="T", url="https://x/y", snippet="s", relevance=0.9)],
    )
    d = r.model_dump()
    assert set(d) == {"answer", "status", "sources", "confidence", "needs_human",
                      "escalation_id", "request_id"}
    assert d["confidence"] is None and d["escalation_id"] is None
    assert d["sources"][0]["image_url"] is None


def test_response_rejects_unknown_status_and_bad_relevance():
    with pytest.raises(ValidationError):
        QueryResponse(answer="a", status="maybe", needs_human=False, request_id="r")
    with pytest.raises(ValidationError):
        Source(title="t", url="u", snippet="s", relevance=1.5)
    with pytest.raises(ValidationError):
        QueryResponse(answer="a", status="answered", needs_human=False, request_id="r",
                      confidence=2.0)


def test_insufficient_evidence_response():
    r = QueryResponse(answer="I don't know.", status="insufficient_evidence",
                      needs_human=True, escalation_id="abc", request_id="r")
    assert r.sources == [] and r.needs_human
