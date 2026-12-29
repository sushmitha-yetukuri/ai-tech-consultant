"""Run live Task 1 evaluations and write one row per case/mode to CSV."""
from __future__ import annotations

import argparse
import asyncio
import csv
import json
import re
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.config import MIGRATIONS_DIR, get_settings
from app.db import PostgresDatabase
from app.rag.answerer import ClaudeAnswerer, GeminiAnswerer
from app.provider_config import llm_provider, selected_model
from app.rag.schemas import GroundedAnswer
from retrieval.index import SearchMode, build_indexer

CASES_PATH = Path(__file__).with_name("cases.jsonl")
RESULTS_DIR = Path(__file__).with_name("results")
MODES: tuple[SearchMode, ...] = ("vector", "keyword", "hybrid")


def load_cases(path: Path = CASES_PATH) -> list[dict[str, Any]]:
    cases = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    if len(cases) != 25:
        raise ValueError(f"expected exactly 25 evaluation cases, found {len(cases)}")
    return cases


def score_case(case: dict[str, Any], answer: GroundedAnswer,
               retrieved_urls: list[str], cited_urls: list[str]) -> dict[str, float | bool]:
    expected_status = case["expected_status"]
    status_correct = answer.status == expected_status
    forbidden = set(case.get("forbidden_sources", []))
    expected_sources = set(case.get("expected_sources", []))
    citation_correct = not any(url in forbidden for url in retrieved_urls + cited_urls)
    if expected_status == "answered":
        citation_correct = (citation_correct and bool(cited_urls)
            and expected_sources.issubset(set(cited_urls))
            and set(cited_urls).issubset(expected_sources))
        terms = [term.casefold() for term in case.get("expected_terms", [])]
        answer_text = answer.answer.casefold()
        quality = (sum(term in answer_text for term in terms) / len(terms)) if terms else float(status_correct)
        if not status_correct:
            quality = 0.0
    else:
        citation_correct = citation_correct and not cited_urls
        quality = float(status_correct and not any(url in forbidden for url in retrieved_urls))
    return {"quality": quality, "citation_correctness": float(citation_correct),
            "abstention_correctness": float(status_correct)}


async def run_evaluation(*, model: str, modes: tuple[SearchMode, ...], top_k: int,
                         output_dir: Path = RESULTS_DIR) -> list[Path]:
    settings = get_settings()
    database = PostgresDatabase(settings.database_url, MIGRATIONS_DIR, settings.embedding_dim)
    await database.connect(attempts=3, delay=1.0)
    try:
        await database.migrate()
        indexer = build_indexer(database)
        import os
        answerer_type = GeminiAnswerer if llm_provider() == "gemini" else ClaudeAnswerer
        key = os.getenv("GEMINI_API_KEY", "") if llm_provider() == "gemini" else settings.anthropic_api_key or ""
        answerer = answerer_type(api_key=key, model=model,
            database=database, timeout_seconds=settings.llm_timeout_seconds)
        cases = load_cases()
        timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
        model_slug = re.sub(r"[^A-Za-z0-9_.-]+", "_", model)
        output_dir.mkdir(parents=True, exist_ok=True)
        paths: list[Path] = []
        for mode in modes:
            path = output_dir / f"eval-{model_slug}-{mode}-{timestamp}.csv"
            columns = ["case_id", "category", "model", "retrieval_mode", "expected_status",
                       "predicted_status", "quality", "citation_correctness",
                       "abstention_correctness", "latency_ms", "cost", "expected_sources",
                       "retrieved_sources", "cited_sources", "answer"]
            with path.open("w", newline="", encoding="utf-8") as stream:
                writer = csv.DictWriter(stream, fieldnames=columns)
                writer.writeheader()
                for case in cases:
                    started = time.perf_counter()
                    before_id = int(await database.pool.fetchval("SELECT COALESCE(MAX(id),0) FROM llm_calls"))
                    evidence = await indexer.search(case["question"], mode=mode, top_k=top_k)
                    if evidence:
                        answer = await answerer.answer(case["question"], evidence)
                    else:
                        answer = GroundedAnswer(status="insufficient_evidence",
                            answer="I don't know based on the available sources.")
                    latency_ms = (time.perf_counter() - started) * 1000
                    cost = await database.pool.fetchval("""SELECT CASE WHEN COUNT(*) FILTER (WHERE cost IS NULL)>0
                        THEN NULL ELSE COALESCE(SUM(cost),0) END FROM llm_calls WHERE id>$1""", before_id)
                    cited_urls = [evidence[index].url for index in answer.source_ids
                                  if 0 <= index < len(evidence)]
                    retrieved_urls = [item.url for item in evidence]
                    scores = score_case(case, answer, retrieved_urls, cited_urls)
                    writer.writerow({"case_id": case["id"], "category": case["category"],
                        "model": model, "retrieval_mode": mode,
                        "expected_status": case["expected_status"], "predicted_status": answer.status,
                        **scores, "latency_ms": latency_ms, "cost": float(cost) if cost is not None else None,
                        "expected_sources": json.dumps(case.get("expected_sources", [])),
                        "retrieved_sources": json.dumps(retrieved_urls),
                        "cited_sources": json.dumps(cited_urls), "answer": answer.answer})
                    stream.flush()
            paths.append(path)
        return paths
    finally:
        await database.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run real Task 1 retrieval and answer evaluations.")
    parser.add_argument("--model-strong", default=None,
                        help="override MODEL_STRONG for this run; output CSV records the model")
    parser.add_argument("--modes", nargs="+", choices=MODES, default=list(MODES))
    parser.add_argument("--top-k", type=int, default=5)
    parser.add_argument("--output-dir", type=Path, default=RESULTS_DIR)
    args = parser.parse_args(argv)
    if args.top_k < 1:
        parser.error("--top-k must be positive")
    settings = get_settings()
    model = args.model_strong or selected_model("strong", settings.model_strong)
    paths = asyncio.run(run_evaluation(model=model, modes=tuple(args.modes),
                                       top_k=args.top_k, output_dir=args.output_dir))
    for path in paths:
        print(path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
