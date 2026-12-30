# Task 1: Knowledge Brain (Python, port 8000)

Shared knowledge service. Tasks 2 and 3 call it over HTTP only.

## Part 1: scaffold (done)

- `app/main.py`: FastAPI app. `GET /health` (200 ok, 503 degraded when the DB is down). `POST /query` validates input and returns 501 until Part 4.
- `app/models.py`: typed `/query` contract (`QueryRequest`, `QueryResponse`, `Source`).
- `app/config.py`: settings from env. `MODEL_FAST`, `MODEL_STRONG` and `DATABASE_URL` have no defaults.
- `app/db.py`: asyncpg pool, retry on connect, forward-only SQL migrations with a lock and a `schema_migrations` table.
- `migrations/001_init.sql`: `pages`, `chunks` (pgvector + generated `tsv`), `escalations`, `expert_knowledge`, `llm_calls`. The vector size comes from `EMBEDDING_DIMENSIONS` (default 1024). Changing it later needs a new migration.

### Run

From the repo root: `docker compose up --build` (Brain at http://localhost:8000/health).

### Test

```bash
pip install -r requirements-dev.txt
pytest                       # unit tests, no database needed
TEST_DATABASE_URL=postgresql://user:pw@localhost:5432/postgres pytest   # adds the migration test
```
The migration test creates and drops its own throwaway database.

## Part 5: Daily refresh and evaluation

The Brain runs a daily refresh loop after startup and exposes protected `POST /ingestion/run`, `GET /ingestion/status`, and `POST /ingestion/rollback` controls. Refreshes save prior article JSON versions, follow the current sitemap, crawl changed pages, deactivate removed page chunks, and index saved articles. Rollback restores the preceding archived content and replaces its searchable chunks. Evaluation cases live in `evaluation/cases.jsonl`; run `python -m evaluation.runner` to compare vector, keyword, and hybrid retrieval. Run the command again with another configured `--model-strong` to create a separate real CSV. The harness records lexical term coverage, citation and abstention checks, measured latency, and logged Gemini cost per case. It does not generate placeholder result files.
