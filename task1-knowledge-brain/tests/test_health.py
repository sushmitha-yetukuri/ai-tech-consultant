from fastapi.testclient import TestClient

from app.main import create_app
from app.models import QueryResponse


class FakeDb:
    def __init__(self, ok: bool) -> None:
        self.ok, self.migrated, self.closed = ok, False, False

    async def connect(self) -> None: ...
    async def close(self) -> None:
        self.closed = True

    async def ping(self) -> bool:
        return self.ok

    async def migrate(self) -> list[str]:
        self.migrated = True
        return []


class FakeQueryService:
    async def query(self, question: str, top_k: int, request_id: str) -> QueryResponse:
        return QueryResponse(answer="A sourced answer", status="answered", needs_human=False,
                             request_id=request_id)


def test_health_ok_and_request_id_header():
    db = FakeDb(True)
    with TestClient(create_app(db=db, auto_migrate=True)) as c:
        r = c.get("/health", headers={"x-request-id": "abc"})
        assert r.status_code == 200
        assert r.json() == {"status": "ok", "database": "ok", "service": "knowledge-brain"}
        assert r.headers["x-request-id"] == "abc"
    assert db.migrated and db.closed


def test_health_degraded_when_db_down():
    with TestClient(create_app(db=FakeDb(False), auto_migrate=False)) as c:
        r = c.get("/health")
        assert r.status_code == 503 and r.json()["status"] == "degraded"
        assert r.headers["x-request-id"]


def test_query_requires_api_key_and_uses_query_service():
    with TestClient(create_app(db=FakeDb(True), auto_migrate=False,
                               query_service=FakeQueryService())) as c:
        denied = c.post("/query", json={"question": "hi"})
        assert denied.status_code == 401
        r = c.post("/query", json={"question": "hi"},
                   headers={"x-api-key": "test-api-key", "x-request-id": "query-1"})
        assert r.status_code == 200
        assert r.json()["answer"] == "A sourced answer"
        assert r.json()["request_id"] == "query-1"


def test_query_validates_input():
    with TestClient(create_app(db=FakeDb(True), auto_migrate=False)) as c:
        r = c.post("/query", json={"question": ""}, headers={"x-api-key": "test-api-key"})
        assert r.status_code == 422 and r.json()["request_id"]
        assert c.post("/query", json={}, headers={"x-api-key": "test-api-key"}).status_code == 422


def test_chat_and_expert_pages_are_served():
    with TestClient(create_app(db=FakeDb(True), auto_migrate=False)) as c:
        assert "Knowledge Brain" in c.get("/").text
        assert "Expert review" in c.get("/expert").text
