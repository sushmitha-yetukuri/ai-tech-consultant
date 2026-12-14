"""CLI entry point for generating a traceable scope proposal."""
from __future__ import annotations
import argparse, asyncio, json, os
from decimal import Decimal
from pathlib import Path
from app.core.brain import HttpBrainClient
from app.core.llm import ClaudeStructuredLLM
from app.core.pipeline import ScopePipeline

def render_markdown(result: object) -> str:
    data = result.model_dump(mode="json")
    lines = [f"# {data['project']['title']}", "", data["scope"]["summary"], "", "> Planning estimate only; not an approved quote.", "", "## Requirements"]
    for req in data["project"]["requirements"]:
        lines.append(f"### {req['id']} — {req['description']} ({req['status']})")
        lines.extend(f"- Source: {q['timestamp'] or 'time unavailable'} — {q['speaker']}: “{q['quote']}”" for q in req["sources"])
        lines.extend(f"- Acceptance: {c}" for c in req["acceptance_criteria"])
    lines.extend(["", "## Feasibility"])
    lines.extend(f"- {d['requirement_id']}: {d['classification']} — {d['explanation']}" for d in data["feasibility"]["decisions"])
    lines.extend(["", "## Tasks and effort"])
    estimates = {e["task_id"]: e for e in data["estimates"]["tasks"]}
    for task in data["scope"]["tasks"]:
        e = estimates[task["task_id"]]
        lines.extend([f"### {task['task_id']}: {task['title']}", task["description"], f"- Hours (low / likely / high): {e['hours_low']} / {e['hours_likely']} / {e['hours_high']}"])
    s = data["estimates"]["summary"]
    lines.extend(["", f"Total hours (low / likely / high): {s['hours_low']} / {s['hours_likely']} / {s['hours_high']}", f"Planning cost range: {s['currency']} {s['cost_low']}–{s['cost_high']} at {s['hourly_rate']}/hour.", "This is a planning estimate, not an approved quote.", "", "## Proposal", data["proposal"]["executive_summary"], "", data["proposal"]["value_statement"]])
    return "\n".join(lines) + "\n"

async def _run(args: argparse.Namespace) -> None:
    fast, strong = os.getenv("MODEL_FAST"), os.getenv("MODEL_STRONG")
    if not fast or not strong: raise SystemExit("MODEL_FAST and MODEL_STRONG must be configured")
    pipeline = ScopePipeline(ClaudeStructuredLLM(), HttpBrainClient(), model_fast=fast, model_strong=strong, hourly_rate=args.hourly_rate, currency=args.currency.upper())
    result = await pipeline.run(args.transcript)
    args.output_dir.mkdir(parents=True, exist_ok=True)
    stem = args.transcript.stem
    (args.output_dir / f"{stem}.json").write_text(json.dumps(result.model_dump(mode="json"), indent=2, ensure_ascii=False)+"\n", encoding="utf-8")
    (args.output_dir / f"{stem}.md").write_text(render_markdown(result), encoding="utf-8")
    print(f"Wrote {args.output_dir / (stem + '.json')} and {args.output_dir / (stem + '.md')}")

def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--transcript", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, default=Path("outputs"))
    parser.add_argument("--hourly-rate", type=Decimal, default=Decimal(os.environ["HOURLY_RATE"]) if os.getenv("HOURLY_RATE") else None)
    parser.add_argument("--currency", default=os.getenv("CURRENCY"))
    args = parser.parse_args()
    if args.hourly_rate is None or args.hourly_rate <= 0: parser.error("provide a positive --hourly-rate or HOURLY_RATE")
    if not args.currency or len(args.currency) != 3 or not args.currency.isalpha(): parser.error("provide --currency or CURRENCY as a three-letter code")
    asyncio.run(_run(args))

if __name__ == "__main__": main()
