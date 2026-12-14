# Task 2: Inbox Agent

TypeScript email triage and drafting core. The agent uses Brain over HTTP only and fails explicitly when Brain is unavailable.

## Setup

```sh
npm install
```

Provide `MODEL_FAST`, `MODEL_STRONG`, `ANTHROPIC_API_KEY`, `CLAUDE_INPUT_COST_PER_MILLION`, and `CLAUDE_OUTPUT_COST_PER_MILLION` for live model calls. Set `BRAIN_URL` to the Brain base URL (defaults to `http://localhost:8000`); if the Brain requires authentication, set `BRAIN_API_KEY`. Token counts, calculated cost, model, task, and latency are logged for each Claude attempt. `LLM_TIMEOUT_MS` controls the model request timeout.

Run a dataset email with `npm run draft -- email-001`. The result is a validated JSON object or an explicit `brain_unavailable` status with no generated reply. Refund/cancellation, quote, high-risk and evidence-weak drafts are held for human review; no money or date commitments are made by the automated draft.

Run `npm test` and `npm run typecheck` for the mocked contract tests and strict TypeScript check. `data/emails.json` contains labeled examples; the final twelve records are held out from the training-style examples. Tests run all records through the pipeline with mocked Brain and model adapters; they do not claim live model quality.

## Part 7: review, learning, autonomy, evaluation

Use Node 24+ and `npm run dev` to serve the review UI at port 3000. Add a persistent volume/path with `INBOX_DB_PATH` for SQLite; it defaults to `.inbox-agent.sqlite` in the Task 2 working directory. Human approve, edit, rejection, and escalation actions require a named `x-reviewer`; system auto-send decisions, failed checks, and prompt rollbacks are also audited. “Send” actions only update the local SQLite record; no email provider is connected. An `Idempotency-Key` is required on review actions so retries do not record another send. Start the UI, enter a reviewer name, prepare a draft, then approve, edit+send, reject+write own, or escalate it.

Draft-vs-final similarity uses normalized token Dice similarity: lowercase Unicode tokens with punctuation removed, then `2 × shared-token-count / total-token-counts`; an unchanged approval additionally requires matching normalized text. Any edit, rejection, escalation, or failed check resets the unchanged-approval counter. Safe low-risk categories unlock simulated auto-send after 20 consecutive unchanged approvals. Refund/cancellation, quote, complaint, legal/security content, and all high-risk messages are never eligible. `AUTONOMY_EDIT_RATE_THRESHOLD` configures the rolling edit-rate limit (default `0.25`); `AUTONOMY_EDIT_WINDOW` sets its review window (default `20`).

Run `npm run learning:weekly` from a host cron once a week. It groups only sanitized recurring correction reasons, writes the candidate `prompts/draft.v2.txt`, runs the same fixed 25 cases before and after with the live Brain and Claude, stores both CSVs and a summary under `src/evaluation/regression-results/`, and activates v2 only when the completed candidate does not regress category accuracy, evidence grounding, or unsafe commitments. Use `npm run learning:rollback` or the UI rollback button to return to v1. To compare two real strong models, set `MODEL_STRONG` and `MODEL_STRONG_COMPARE`, then run `npm run eval`; per-case classification, evidence grounding, unsafe commitment, observed edit rate, token/cost logs, and latency are written under `src/evaluation/results/`. No result files are made from mocked values.

Failed checks after classification reset the known category’s eligibility. When a Brain or model failure occurs before a category is known, all category counters reset conservatively; this avoids using evaluation-only labels to decide runtime autonomy.
