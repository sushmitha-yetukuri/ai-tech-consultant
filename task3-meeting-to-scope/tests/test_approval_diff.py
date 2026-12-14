from __future__ import annotations
from decimal import Decimal
from pathlib import Path
import pytest
from fastapi.testclient import TestClient
from app.core.schemas import (Priority, ProjectScope, Requirement, RequirementStatus)
from app.core.schemas import (EstimateSummary, EstimationPlan, FeasibilityOutput, PipelineOutput,
    Proposal, ScopePlan, ScopeTask, TaskEstimate)
from approval.store import ApprovalError, ProjectStore
from app.main import create_app
from scope_diff.compare import compare_scopes, reconcile_incremental_estimates

def _scope(text: str, rid: str = "REQ-0123456789") -> ProjectScope:
    return ProjectScope(title="Search", requirements=[Requirement(id=rid, description=text,
        sources=[{"timestamp":"00:00:01", "speaker":"Maya", "quote":text}],
        status=RequirementStatus.CONFIRMED, priority=Priority.MUST,
        acceptance_criteria=["Search works."])])

def test_last_human_approved_scope_is_the_baseline(tmp_path: Path) -> None:
    store = ProjectStore(tmp_path / "projects.sqlite3")
    first = store.create_draft("website", {"summary":"A"})
    assert store.approved_baseline("website") is None
    approved = store.approve(first["id"], "Reviewer One")
    later_draft = store.create_draft("website", {"summary":"B"})
    assert store.approved_baseline("website")["id"] == approved["id"]
    assert later_draft["state"] == "draft"

def test_unapproved_version_is_not_sendable(tmp_path: Path) -> None:
    store = ProjectStore(tmp_path / "projects.sqlite3")
    draft = store.create_draft("website", {"scope": []})
    with pytest.raises(ApprovalError):
        store.get_sendable(draft["id"])
    assert store.get_sendable(store.approve(draft["id"], "Named Expert")["id"])["reviewer"] == "Named Expert"

def test_diff_reports_modification_addition_and_removal() -> None:
    baseline = {"id":"approved-v1"}
    before = ProjectScope(title="Search", requirements=[
        _scope("Search products by model and title").requirements[0],
        _scope("Show featured carousel", "REQ-AAAAAAAAAA").requirements[0]])
    after = ProjectScope(title="Search", requirements=[
        _scope("Search products by model, title, and SKU", "REQ-BBBBBBBBBB").requirements[0],
        _scope("Allow customers to save searches", "REQ-CCCCCCCCCC").requirements[0]])
    report = compare_scopes("website", baseline, before, after)
    changes = {item.change for item in report.changes}
    assert changes == {"modified", "added", "removed"}
    assert report.baseline_version_id == "approved-v1"

def test_reestimate_preserves_prior_estimate_for_unchanged_task() -> None:
    req1 = _scope("SKU search", "REQ-0123456789").requirements[0]
    req2 = _scope("Mobile filters", "REQ-AAAAAAAAAA").requirements[0]
    revised_req2 = req2.model_copy(update={"description":"Mobile filter drawer with Apply"})
    baseline_project = ProjectScope(title="Search", requirements=[req1, req2])
    revised_project = ProjectScope(title="Search", requirements=[req1, revised_req2])
    tasks = [ScopeTask(task_id="TASK-001", title="SKU", description="Search", requirement_ids=[req1.id], dependencies=[], acceptance_criteria=["Works"]),
             ScopeTask(task_id="TASK-002", title="Mobile", description="Filters", requirement_ids=[req2.id], dependencies=[], acceptance_criteria=["Works"])]
    def output(project: ProjectScope, estimates: list[TaskEstimate]) -> PipelineOutput:
        scope = ScopePlan(summary="Plan", tasks=tasks, assumptions=[], out_of_scope=[], open_questions=[])
        summary = EstimateSummary(currency="USD", hourly_rate=Decimal("100"), hours_low=Decimal("0"), hours_likely=Decimal("0"), hours_high=Decimal("0"), cost_low=Decimal("0"), cost_likely=Decimal("0"), cost_high=Decimal("0"))
        return PipelineOutput(request_id="test-trace", project=project, feasibility=FeasibilityOutput(decisions=[]), scope=scope,
            estimates=EstimationPlan(tasks=estimates, shared_assumptions=[], summary=summary),
            proposal=Proposal(title="Search", executive_summary="Draft", value_statement="Value", delivery_approach=["Build"], client_responsibilities=[], next_steps=["Review"], estimate=summary, assumptions=[], exclusions=[]))
    baseline = output(baseline_project, [TaskEstimate(task_id="TASK-001", hours_low=1, hours_likely=2, hours_high=3, assumptions=["Old"]), TaskEstimate(task_id="TASK-002", hours_low=4, hours_likely=5, hours_high=6, assumptions=["Old"])])
    revised = output(revised_project, [TaskEstimate(task_id="TASK-001", hours_low=10, hours_likely=20, hours_high=30, assumptions=["New"]), TaskEstimate(task_id="TASK-002", hours_low=40, hours_likely=50, hours_high=60, assumptions=["New"])])
    report = compare_scopes("website", {"id":"approved-v1"}, baseline_project, revised_project)
    result = reconcile_incremental_estimates(baseline, revised, report)
    assert result.estimates.tasks[0].hours_likely == Decimal("2")
    assert result.estimates.tasks[1].hours_likely == Decimal("50")
    assert report.affected_task_ids == ["TASK-002"]

def test_send_route_blocks_a_draft_and_ui_is_served(tmp_path: Path) -> None:
    store = ProjectStore(tmp_path / "projects.sqlite3")
    draft = store.create_draft("website", {"draft": True})
    client = TestClient(create_app(store))
    page = client.get("/", headers={"x-request-id":"scope-ui-trace-16"})
    assert page.status_code == 200
    assert page.headers["x-request-id"] == "scope-ui-trace-16"
    assert "Version history" in page.text and "Approve displayed draft" in page.text
    blocked = client.post(f"/projects/website/versions/{draft['id']}/send")
    assert blocked.status_code == 409
    approved = client.post(f"/projects/website/versions/{draft['id']}/approve", json={"reviewer":"Review Person"})
    assert approved.status_code == 200
    sent = client.post(f"/projects/website/versions/{draft['id']}/send")
    assert sent.status_code == 200 and sent.json()["simulated"] is True

def test_transcript_upload_shows_utf8_failure_and_config_failure(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    client = TestClient(create_app(ProjectStore(tmp_path / "projects.sqlite3")))
    invalid = client.post("/projects/website/transcripts?hourly_rate=100&currency=USD", content=b"\xff")
    assert invalid.status_code == 400
    monkeypatch.delenv("MODEL_FAST", raising=False)
    monkeypatch.delenv("MODEL_STRONG", raising=False)
    unconfigured = client.post("/projects/website/transcripts?hourly_rate=100&currency=USD", content=b"00:00:01 Maya: Hello")
    assert unconfigured.status_code == 503
