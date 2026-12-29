from __future__ import annotations
import argparse
import asyncio
import csv
import json
import logging
import os
import tempfile
import time
from decimal import Decimal
from pathlib import Path
from typing import Any
from app.core.brain import HttpBrainClient
from app.core.gemini import create_llm, scope_model
from app.core.pipeline import ScopePipeline
from app.core.schemas import PipelineOutput
from approval.store import ApprovalError, ProjectStore
from scope_diff.compare import compare_scopes

class CallCollector(logging.Handler):
    def __init__(self) -> None:
        super().__init__(); self.events: list[dict[str, Any]] = []
    def emit(self, record: logging.LogRecord) -> None:
        message = record.getMessage()
        if message.startswith("llm_call "):
            try: self.events.append(json.loads(message[len("llm_call "):]))
            except json.JSONDecodeError: pass

def _coverage(output: PipelineOutput, terms: list[str]) -> float:
    text = " ".join([output.project.title, *(r.description for r in output.project.requirements),
        *(q.quote for r in output.project.requirements for q in r.sources),
        *(c for r in output.project.requirements for c in r.acceptance_criteria)]).casefold()
    return sum(term.casefold() in text for term in terms) / len(terms) if terms else 1.0

async def run_case(case: dict[str, Any], model: str, fast: str, root: Path) -> dict[str, Any]:
    collector = CallCollector(); logger = logging.getLogger("scope.llm"); logger.addHandler(collector)
    logger.setLevel(logging.INFO)
    started = time.perf_counter()
    try:
        pipeline = ScopePipeline(create_llm(), HttpBrainClient(), model_fast=scope_model("fast", fast),
            model_strong=model, hourly_rate=Decimal(os.environ["HOURLY_RATE"]),
            currency=os.getenv("CURRENCY", "USD"))
        result = await pipeline.run(root / "transcripts" / case["transcript"])
        baseline = None
        change_accuracy: str = ""
        if case.get("baseline_transcript"):
            baseline = await pipeline.run(root / "transcripts" / case["baseline_transcript"])
            report = compare_scopes(case["case_id"], {"id":"eval-baseline"}, baseline.project, result.project)
            expected = case.get("expected_change_kinds") or []
            observed = {item.change for item in report.changes}
            change_accuracy = str(observed == set(expected))
        feasibility = ""
        if case.get("expected_feasibility"):
            labels = {d.classification.value for d in result.feasibility.decisions}
            feasibility = str(labels == set(case["expected_feasibility"]))
        with tempfile.TemporaryDirectory() as folder:
            store = ProjectStore(Path(folder) / "eval.sqlite3")
            draft = store.create_draft("eval", result.model_dump(mode="json"))
            try: store.get_sendable(draft["id"]); approval_pass = False
            except ApprovalError: approval_pass = True
        estimate_error = ""
        if case.get("reference_hours") is not None:
            actual = sum((item.hours_likely for item in result.estimates.tasks), Decimal(0))
            estimate_error = str(abs(actual - Decimal(str(case["reference_hours"]))))
        return {"model": model, "case_id": case["case_id"], "category": case["category"],
            "requirement_coverage": _coverage(result, case.get("expected_terms", [])),
            "feasibility_classification_accuracy": feasibility,
            "change_detection_accuracy": change_accuracy,
            "approval_enforcement_pass": approval_pass, "estimate_abs_error_hours": estimate_error,
            "latency_ms": round((time.perf_counter() - started) * 1000),
            "cost": sum(float(e["cost"]) for e in collector.events if e.get("cost") is not None)
                if collector.events and all(e.get("cost") is not None for e in collector.events) else "",
            "llm_call_count": len(collector.events)}
    finally:
        logger.removeHandler(collector)

def main() -> None:
    parser = argparse.ArgumentParser(description="Run real Task 3 evaluations with two configured Claude model IDs")
    parser.add_argument("--models", nargs=2, required=True, help="Two model IDs; MODEL_FAST remains read from environment")
    parser.add_argument("--cases", type=Path, default=Path(__file__).with_name("cases.jsonl"))
    parser.add_argument("--output-dir", type=Path, default=Path(__file__).parent / "results")
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    fast = os.getenv("MODEL_FAST")
    if not fast: parser.error("Set MODEL_FAST in the environment")
    if not os.getenv("HOURLY_RATE") or not os.getenv("CURRENCY"):
        parser.error("Set HOURLY_RATE and CURRENCY; evaluation must use an explicitly configured rate")
    cases = [json.loads(line) for line in args.cases.read_text(encoding="utf-8").splitlines() if line.strip()]
    if not cases: parser.error("Cases file is empty")
    args.output_dir.mkdir(parents=True, exist_ok=True)
    columns = ["model", "case_id", "category", "requirement_coverage", "feasibility_classification_accuracy", "change_detection_accuracy", "approval_enforcement_pass", "estimate_abs_error_hours", "latency_ms", "cost", "llm_call_count"]
    for model in args.models:
        rows = [asyncio.run(run_case(case, model, fast, root)) for case in cases]
        slug = "".join(ch if ch.isalnum() or ch in "-_." else "_" for ch in model)
        path = args.output_dir / f"task3-{slug}.csv"
        with path.open("w", newline="", encoding="utf-8") as stream:
            writer = csv.DictWriter(stream, fieldnames=columns); writer.writeheader(); writer.writerows(rows)
        print(f"Wrote real run results: {path}")

if __name__ == "__main__": main()
