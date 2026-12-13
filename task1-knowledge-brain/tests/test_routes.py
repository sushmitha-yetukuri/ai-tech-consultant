from __future__ import annotations

from datetime import datetime, timezone

from fastapi.testclient import TestClient

from app.escalation.service import EscalationView
from app.main import create_app


class Db:
    async def connect(self): ...
    async def close(self): ...
    async def ping(self): return True
    async def migrate(self): return []


class EscalationApi:
    def __init__(self):
        self.question = ""
        self.answer = ""
        self.status = "open"

    async def create(self, question, evidence):
        self.question = question
        return self.view()

    async def list(self, status="open"):
        return [self.view()] if status == self.status else []

    async def resolve(self, escalation_id, answer):
        self.answer = answer
        self.status = "resolved"
        return self.view(version=1)

    def view(self, version=None):
        return EscalationView(id="00000000-0000-0000-0000-000000000001", question=self.question,
            evidence=[], status=self.status, created_at=datetime.now(timezone.utc), version=version)


def test_escalation_endpoints_create_list_and_resolve_with_auth():
    service = EscalationApi()
    with TestClient(create_app(db=Db(), auto_migrate=False, api_key="route-test-key",
                               escalation_service=service)) as client:
        denied = client.get("/escalations?status=open")
        assert denied.status_code == 401
        headers = {"x-api-key": "route-test-key"}
        created = client.post("/escalations", headers=headers,
                              json={"question": "How do I export?", "evidence": []})
        assert created.status_code == 201 and created.json()["status"] == "open"
        assert len(client.get("/escalations?status=open", headers=headers).json()) == 1
        resolved = client.post("/escalations/00000000-0000-0000-0000-000000000001/resolve",
            headers=headers, json={"answer": "Use the Export page."})
        assert resolved.status_code == 200 and resolved.json()["version"] == 1
        assert client.get("/escalations?status=open", headers=headers).json() == []
