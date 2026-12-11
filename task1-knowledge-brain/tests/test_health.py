from fastapi.testclient import TestClient

from app.main import create_app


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


def test_query_is_501_with_typed_error():
    with TestClient(create_app(db=FakeDb(True), auto_migrate=False)) as c:
        r = c.post("/query", json={"question": "hi"})
        assert r.status_code == 501
        assert r.json()["error"] == "not_implemented" and r.json()["request_id"]


def test_query_validates_input():
    with TestClient(create_app(db=FakeDb(True), auto_migrate=False)) as c:
        assert c.post("/query", json={"question": ""}).status_code == 422
        assert c.post("/query", json={}).status_code == 422
