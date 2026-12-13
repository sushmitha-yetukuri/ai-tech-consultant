# Task 2: Inbox Agent

TypeScript email triage and drafting core. The agent uses Brain over HTTP only and fails explicitly when Brain is unavailable.

## Setup

```sh
npm install
```

Provide `MODEL_FAST`, `MODEL_STRONG`, `ANTHROPIC_API_KEY`, `CLAUDE_INPUT_COST_PER_MILLION`, and `CLAUDE_OUTPUT_COST_PER_MILLION` for live model calls. Set `BRAIN_URL` to the Brain base URL (defaults to `http://localhost:8000`); if the Brain requires authentication, set `BRAIN_API_KEY`. Token counts, calculated cost, model, task, and latency are logged for each Claude attempt. `LLM_TIMEOUT_MS` controls the model request timeout.

Run a dataset email with `npm run draft -- email-001`. The result is a validated JSON object or an explicit `brain_unavailable` status with no generated reply. Refund/cancellation, quote, high-risk and evidence-weak drafts are held for human review; no money or date commitments are made by the automated draft.

Run `npm test` and `npm run typecheck` for the mocked contract tests and strict TypeScript check. `data/emails.json` contains labeled examples; the final twelve records are held out from the training-style examples. Tests run all records through the pipeline with mocked Brain and model adapters; they do not claim live model quality.
