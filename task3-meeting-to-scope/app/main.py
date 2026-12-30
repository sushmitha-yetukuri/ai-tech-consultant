from __future__ import annotations
import os
import tempfile
from decimal import Decimal
from pathlib import Path
from typing import Any
from uuid import uuid4
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse
from pydantic import BaseModel, Field
from app.core.brain import HttpBrainClient
from app.core.gemini import create_llm, scope_model
from app.core.request_context import request_id as current_request_id
from app.core.pipeline import ScopePipeline
from app.core.schemas import PipelineOutput
from approval.store import ApprovalError, ProjectStore
from scope_diff.compare import compare_scopes, reconcile_incremental_estimates

class ApprovalRequest(BaseModel):
    reviewer: str = Field(min_length=1, max_length=200)


def create_app(store: ProjectStore | None = None) -> FastAPI:
    app = FastAPI(title="Meeting to Scope", version="1.0")
    default_db = Path(tempfile.gettempdir()) / "task3-meeting-to-scope.sqlite3"
    app.state.store = store or ProjectStore(Path(os.getenv("SCOPE_DB_PATH", str(default_db))))

    @app.middleware("http")
    async def request_id_middleware(request: Request, call_next: Any) -> Any:
        candidate = request.headers.get("x-request-id", "")
        request_id = candidate if candidate and len(candidate) <= 128 and candidate.isprintable() else uuid4().hex
        request.state.request_id = request_id
        token = current_request_id.set(request_id)
        try:
            response = await call_next(request)
        finally:
            current_request_id.reset(token)
        response.headers["x-request-id"] = request_id
        return response

    @app.get("/", response_class=HTMLResponse)
    async def review_page() -> str:
        return _PAGE

    @app.post("/projects/{project_id}/transcripts")
    async def upload_transcript(project_id: str, request: Request,
                                hourly_rate: Decimal, currency: str) -> dict[str, Any]:
        if hourly_rate <= 0 or len(currency) != 3 or not currency.isalpha():
            raise HTTPException(422, "Provide a positive hourly rate and a 3-letter currency")
        content = bytearray()
        async for block in request.stream():
            content.extend(block)
            if len(content) > 2_000_000:
                raise HTTPException(413, "Transcript exceeds the 2 MB upload limit")
        try:
            text = content.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise HTTPException(400, "Transcript must be UTF-8 text") from exc
        temp_path = Path(tempfile.gettempdir()) / f"scope-{uuid4().hex}.txt"
        try:
            temp_path.write_text(text, encoding="utf-8")
            if not os.getenv("GEMINI_API_KEY"):
                raise HTTPException(503, "GEMINI_API_KEY is required")
            model_fast, model_strong = os.getenv("MODEL_FAST", ""), os.getenv("MODEL_STRONG", "")
            try:
                fast = scope_model("fast", model_fast)
                strong = scope_model("strong", model_strong)
                llm = create_llm()
            except ValueError as exc:
                raise HTTPException(503, str(exc)) from exc
            result = await ScopePipeline(llm, HttpBrainClient(), model_fast=fast,
                model_strong=strong, hourly_rate=hourly_rate, currency=currency.upper()).run(
                    temp_path, request_id=request.state.request_id)
        except HTTPException:
            raise
        except Exception as exc:
            raise HTTPException(502, f"Transcript analysis failed: {type(exc).__name__}") from exc
        finally:
            temp_path.unlink(missing_ok=True)
        approved = app.state.store.approved_baseline(project_id)
        if approved is not None:
            baseline_output = PipelineOutput.model_validate(approved["payload"])
            report = compare_scopes(project_id, approved, baseline_output.project, result.project)
            result = reconcile_incremental_estimates(baseline_output, result, report)
        record = app.state.store.create_draft(project_id, result.model_dump(mode="json"))
        return {"version": record, "pipeline": result.model_dump(mode="json")}

    @app.get("/projects/{project_id}/versions")
    async def versions(project_id: str) -> list[dict[str, Any]]:
        return app.state.store.list_versions(project_id)

    @app.get("/projects/{project_id}/diff/{version_id}")
    async def diff(project_id: str, version_id: str) -> dict[str, Any]:
        baseline = app.state.store.approved_baseline(project_id)
        revision = app.state.store.get_version(version_id)
        if revision is None or revision["project_id"] != project_id:
            raise HTTPException(404, "Version not found for this project")
        if baseline is None:
            raise HTTPException(409, "Approve a baseline scope before comparing revisions")
        old_output = PipelineOutput.model_validate(baseline["payload"])
        new_output = PipelineOutput.model_validate(revision["payload"])
        report = compare_scopes(project_id, baseline, old_output.project, new_output.project)
        old_exclusions = old_output.scope.out_of_scope
        report.out_of_scope_quote_extras = [quote.quote for req in new_output.project.requirements
            for quote in req.sources if _is_scope_extra(quote.quote, old_exclusions)]
        report.baseline_assumptions = old_output.scope.assumptions
        report.revised_assumptions = new_output.scope.assumptions
        report.revised_estimates = new_output.estimates
        changed_ids = {change.requirement_id for change in report.changes}
        report.affected_task_ids = [task.task_id for task in new_output.scope.tasks
            if changed_ids.intersection(task.requirement_ids)]
        return report.model_dump(mode="json")

    @app.post("/projects/{project_id}/versions/{version_id}/approve")
    async def approve(project_id: str, version_id: str, request: ApprovalRequest) -> dict[str, Any]:
        version = app.state.store.get_version(version_id)
        if version is None or version["project_id"] != project_id:
            raise HTTPException(404, "Version not found for this project")
        try:
            return app.state.store.approve(version_id, request.reviewer)
        except ApprovalError as exc:
            raise HTTPException(422, str(exc)) from exc

    @app.post("/projects/{project_id}/versions/{version_id}/send")
    async def send(project_id: str, version_id: str) -> JSONResponse:
        version = app.state.store.get_version(version_id)
        if version is None or version["project_id"] != project_id:
            raise HTTPException(404, "Version not found for this project")
        try:
            sendable = app.state.store.get_sendable(version_id)
        except ApprovalError as exc:
            raise HTTPException(409, str(exc)) from exc
        # Part 9 simulates sending; no email or external delivery occurs.
        return JSONResponse({"status": "sendable", "simulated": True, "version": sendable})

    return app


def _overlaps(quote: str, exclusion: str) -> bool:
    left = set(quote.lower().split()); right = set(exclusion.lower().split())
    return bool(left and right and len(left & right) / len(left | right) >= 0.35)

def _is_scope_extra(quote: str, exclusions: list[str]) -> bool:
    lowered = quote.casefold()
    return any(phrase in lowered for phrase in ("remove", "not needed", "out of scope")) or any(
        _overlaps(quote, exclusion) for exclusion in exclusions)


app = create_app()

_PAGE = (Path(__file__).resolve().parents[1] / "ui" / "index.html").read_text(encoding="utf-8")
