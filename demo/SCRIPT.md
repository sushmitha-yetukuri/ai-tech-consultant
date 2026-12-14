# Ten-minute demo script

Use a terminal with the compose stack running and a configured `.env`. Keep the Task 1, Task 2, and Task 3 browser tabs open. Do not claim live model quality or cost figures while EVALS.md is pending.

## 0:00–0:30 — Face intro

**Say:** “I built three review workflows for a technical support consultant: answers grounded in a knowledge base, inbox drafts tied to evidence, and a scope proposal traced to what people said in a meeting. The system keeps human approval for decisions that could make commitments.”

Show your face for this introduction, then share the browser.

## 0:30–2:30 — Task 1: Knowledge Brain

Open `http://localhost:8000/`. Ask a question whose answer is present in the currently indexed support pages. Point to the answer and click a source to show where the fact came from. If no relevant article is indexed, show the explicit insufficient-evidence response instead of presenting it as a success.

Then show the request ID in the query response/header and explain that Inbox and Scope call this service through HTTP.

**Evidence to show:** `task1-knowledge-brain/app/routes/query.py`, retrieval modules, and `shared-docs/query-contract.md`.

## 2:30–4:30 — Task 2: Inbox review

Open `http://localhost:3000/`, select a how-to email, and prepare a draft. Show the predicted category, urgency/risk, Brain source link, draft, and returned request ID. Approve the draft, then show the simulated final reply and audit history. Explain that no email provider is connected.

If time allows, select a refund or quote email and show that the draft remains under human review.

**Evidence to show:** `task2-inbox-agent/src/feedback/store.ts`, `src/app/page.tsx`, and the fixed evaluation case file. State that live comparison results are pending until the model runner has been run.

## 4:30–7:00 — Task 3: Meeting to Scope

Open `http://localhost:8100/`. Upload `task3-meeting-to-scope/transcripts/a.txt`, enter the configured planning rate and currency, and submit. Review the requirement IDs, exact timestamped source quotes, feasibility decisions, task estimates, and proposal preview. Explain that the estimate is planning information, not an approved quote.

Approve the draft using a named reviewer. Upload transcript C under the same project ID and show the change comparison against the last approved version. Point out additions, modifications, removals or out-of-scope quotes, assumptions, open questions, and the affected estimates. Show the version history and explain that an unapproved version cannot be marked sendable.

**Evidence to show:** `task3-meeting-to-scope/approval/store.py`, `scope_diff/compare.py`, and the upload/diff/approval routes in `app/main.py`.

## 7:00–8:00 — Cross-service evidence

Open `shared-docs/query-contract.md` and the Compose health checks. Show that the smoke command sends one question, one email, and one transcript and checks their request IDs. If you ran it during rehearsal, show that run’s terminal output; do not present an unrun smoke as a pass.

## 8:00–9:00 — One real failure

Reproduce a real service failure without fabricating an evaluation result:

1. Stop the Brain briefly: `docker compose stop brain`.
2. Request a draft from Inbox: `curl -i -X POST http://localhost:3000/api/draft/email-001`.
3. Show the explicit `brain_unavailable` response, its request ID, and the absence of a reply draft.
4. Restore the Brain: `docker compose start brain` and wait until it is healthy.

**Say:** “When evidence retrieval is unavailable, the Inbox Agent fails closed and returns no made-up reply. This is a live outage demonstration, not a model-quality score.”

## 9:00–10:00 — Limits and close

Explain that the sample transcripts and emails are fixtures, the sends are simulated, and the live model evaluations remain pending until credentials and reviewed references are supplied. Estimates depend on transcript quality and explicit rate settings. Ask for questions.
