# AI Tech Consultant

A three-part capstone for support teams: a source-citing knowledge service, an evidence-grounded inbox assistant, and a transcript-to-scope workflow with human approval.

## Run the integrated stack

1. Copy `.env.example` to `.env` and set `ANTHROPIC_API_KEY`, both Claude cost rates, and a real `HOURLY_RATE`/`CURRENCY`. Choose model IDs through `MODEL_FAST` and `MODEL_STRONG`. Set a non-default `BRAIN_API_KEY` for anything beyond a local demo.
2. From the repository root, start all four containers and wait for health checks:

   ```sh
   docker compose up --build --wait
   ```

3. Open Inbox at [http://localhost:3000](http://localhost:3000), Scope at [http://localhost:8100](http://localhost:8100), or the Brain at [http://localhost:8000](http://localhost:8000). Ports are fixed. SQLite and Postgres data use named volumes.

For a live end-to-end check (three Claude-backed calls; may incur API cost), run `./scripts/smoke.sh`. It starts the compose stack, checks a Brain query, drafts one email, uploads Meeting A, and verifies that request IDs reach Task 1 and return in each task’s output. It requires Docker Compose, curl, Node, and configured model credentials.

## Tests

- Brain: `python -m pytest -p no:cacheprovider` in `task1-knowledge-brain/`.
- Inbox: `npm test -- --run` and `npm run typecheck` in `task2-inbox-agent/`.
- Scope: `python -m pytest -p no:cacheprovider` in `task3-meeting-to-scope/`.

## Boundaries

Tasks 2 and 3 call the Brain only through `BRAIN_URL` and the shared HTTP contract in `shared-docs/query-contract.md`. Knowledge pages, emails, and transcripts are untrusted input. Inbox sending and Scope sending are simulated; people approve consequential work. Live evaluation summaries are in [EVALS.md](EVALS.md); unrun metrics are marked pending.
