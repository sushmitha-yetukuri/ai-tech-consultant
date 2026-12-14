# Task 3: Meeting to Scope

This core turns a timestamped customer conversation into traceable requirements, Brain-backed feasibility, a delivery scope, an effort estimate, and a proposal draft. Transcript text and retrieved Brain evidence are treated as untrusted data. Tasks 2 and 3 access the Knowledge Brain only over HTTP.

## Setup

```sh
python -m venv .venv
python -m pip install -r requirements.txt
```

For live runs, set `ANTHROPIC_API_KEY`, `MODEL_FAST`, `MODEL_STRONG`, `CLAUDE_INPUT_COST_PER_MILLION`, and `CLAUDE_OUTPUT_COST_PER_MILLION`. The Brain base URL is `BRAIN_URL` (default `http://localhost:8000`); set `BRAIN_API_KEY` when the Brain requires it. `LLM_TIMEOUT_SECONDS` controls model requests. Set `HOURLY_RATE` and `CURRENCY` or pass the rate and currency on the command line.

Run a transcript from this folder:

```sh
python -m app.run --transcript transcripts/a.txt --hourly-rate 150 --currency USD
```

The command writes JSON and Markdown to `transcripts/outputs/` by default. The estimate includes effort ranges and a calculated non-binding cost range; it is explicitly not an approved quote. Use `--output-dir` to select another output location.

## Transcript format

The loader accepts timestamped lines such as `00:01:24 Speaker: words` and `[00:01:24] Speaker: words`. It also accepts section headings; transcripts without headings are treated as one section. The sample A, B, and C transcripts are replaceable fixtures, not customer recordings.

## Tests

```sh
python -m pytest
```

Tests use mocked model and Brain clients. They verify source traceability, stable requirement IDs, missing-Brain abstention, estimates, and proposal generation; they do not claim live model results.

## Part 8 pipeline

The transcript analyst, project requirement merger, HTTP-only Brain feasibility agent, scope agent, estimator, and proposal agent have separate Pydantic contracts. Claude calls use versioned prompts, schema/source validation retries, and structured token, cost, and latency logs. Missing or weak Brain evidence produces `needs_clarification`. The A/B/C files are replaceable sample transcripts; the loader also accepts common speaker/timestamp layouts. The Docker image packages the FastAPI review server, prompts, and transcript fixtures. The CLI remains available through `python -m app.run`.

## Part 9 review, revisions, and evaluations

Run the review server with `uvicorn app.main:app --host 0.0.0.0 --port 8100`. It stores draft and approved versions in SQLite (`SCOPE_DB_PATH` can select the database). A version is sendable only after a named reviewer approves it; send is simulated and does not deliver a message. The approved baseline is the latest human-approved version, regardless of newer drafts. `scope_diff` reports stable-ID and semantic matches, additions, modifications, removals, unresolved questions, and impacted tasks. `evaluation/cases.jsonl` contains 25 fixture-based cases; set `MODEL_COMPARE` to the second model ID and run `python -m evaluation.run --models "$MODEL_STRONG" "$MODEL_COMPARE"` with `MODEL_FAST`, `HOURLY_RATE`, `CURRENCY`, API credentials, and cost rates configured to write real per-case CSVs for both supplied models. Feasibility accuracy and estimate error remain blank where a reviewed reference label or reference estimate has not been supplied; no evaluation result is fabricated.
