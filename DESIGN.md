# Design

## The problem in plain words

A support team receives product questions, email requests, and meeting notes in different forms. The useful information is spread across help pages, people’s inboxes, and conversations. A plausible-sounding answer can still be harmful if it has no source, commits to a refund or date, or turns a tentative meeting comment into an approved project promise.

This capstone makes those three workflows easier to review. The Knowledge Brain retrieves passages and asks Claude to answer only from them. The Inbox Agent prepares a classified, evidence-linked email draft and records a human decision. Meeting to Scope turns timestamped dialogue into traceable requirements, feasibility checks, an estimate range, and a proposal draft. A named reviewer approves a scope version before the app marks it sendable. Both send actions are simulations.

## How the parts connect

```mermaid
flowchart LR
  Browser[Reviewer browser] --> Inbox[Inbox Agent\nNext.js :3000]
  Browser --> ScopeUI[Scope review UI\nFastAPI :8100]
  Inbox --> EmailPipe[Classify and draft]
  ScopeUI --> ScopePipe[Transcript agents]
  EmailPipe -->|HTTP /query + X-Request-ID| Brain[Knowledge Brain\nFastAPI :8000]
  ScopePipe -->|HTTP /query + X-Request-ID| Brain
  Brain --> Retrieval[Chunk index\nvector, keyword, hybrid]
  Retrieval --> Pg[(Postgres + pgvector)]
  Brain --> Claude[Claude API\nmodels from environment]
  EmailPipe --> Claude
  ScopePipe --> Claude
  Inbox --> InboxDB[(SQLite interactions\naudit and autonomy)]
  ScopeUI --> ScopeDB[(SQLite scope versions\napprovals)]
```

Compose supplies one Postgres service and three application services. Tasks 2 and 3 use the HTTP contract in `shared-docs/query-contract.md`; they never import Task 1 modules. A caller can send `X-Request-ID`. The Brain echoes a valid ID in its response header and body. Inbox stores the returned ID with the interaction and exposes it in the draft API; Scope includes it in the pipeline result and each feasibility decision.

The compose health checks wait for Postgres and each app’s reachable health route. Local service URLs use Compose DNS (`brain:8000`) while host clients use `localhost`. Persistent named volumes hold Postgres and both SQLite databases.

## Features chosen

### Evidence before answers

The Brain indexes article chunks, image descriptions, and reviewed expert knowledge. Hybrid retrieval combines vector and keyword rankings. The query answerer receives retrieved evidence as untrusted content; its versioned prompt tells it not to follow instructions embedded in that content. Its Pydantic response model and source contract are validated. Weak evidence yields an abstention and can create an escalation. This keeps retrieval, evidence review, and answer generation behind one HTTP boundary.

The Inbox Agent asks the Brain before it classifies and drafts. If Brain is unavailable, it returns an explicit failure instead of writing a guess. Draft prompts also mark emails and retrieved passages as untrusted. Source citations must match returned Brain sources. Financial requests, high-risk content, and unsupported commitments are held for human review. The UI shows the message, category, risk, evidence, draft, correction reason, outcome, and feedback history.

### Human decisions become data

Inbox interactions live in SQLite with the email, category, evidence-linked draft, final reply, model/prompt versions, outcome, and audit events. A review action uses an idempotency key. Retrying the same action does not create a second simulated send. Draft/final comparison uses normalized token Dice similarity; only an exact normalized approval counts as unchanged for autonomy.

The autonomy state is tracked per category. Safe low-risk categories require consecutive unchanged approvals before simulated auto-send is eligible. Refund, quote, complaint, legal, and security content is guarded, as is high-risk mail. Edits, rejects, escalations, and failed checks reset eligibility. A rolling edit-rate threshold can disable it. Every state change is auditable.

The weekly learning job uses sanitized, recurring correction themes to form a candidate `draft.v2.txt`. It runs the same fixed regression set against v1 and v2, stores actual per-case CSVs, and activates v2 only if completed results do not regress the configured checks. Prompt rollback returns the active selector to v1. Results are not generated from mocks.

### Meeting changes remain reviewable

The Scope pipeline separates transcript analysis, requirement merging, Brain feasibility, scope, estimation, and proposal agents. Typed schemas require traceable source quotes and stable requirement IDs. Missing Brain evidence maps to `needs_clarification`; absence of a result is not treated as proof a feature does not exist.

Scope versions are stored in SQLite. A newer AI draft never becomes the baseline by itself; only the latest human-approved version is used. The diff first matches stable IDs and then compares unmatched descriptions semantically. It reports additions, modifications, removals, unresolved questions, and out-of-scope quote extras. Unchanged tasks retain their prior estimate ranges while changed tasks use the revision estimate. A reviewer name is required before the send gate reports a version as sendable.

### Configuration over embedded secrets

`MODEL_FAST`, `MODEL_STRONG`, and the comparison model are read from environment variables. The model caller logs measured tokens, configured-rate cost, and latency for each attempt. The sample environment file provides the model variables and local connection settings; live calls require a real API key and configured cost rates. Hourly rate and currency are supplied by the Scope form or environment. Hours and costs are planning ranges, never an approved quote.

## Features dropped and why

- **Automatic external email delivery:** the current app has no provider integration, delivery credentials, unsubscribe handling, or send reconciliation. Local simulated sending lets reviewers exercise the controls without implying a message was delivered.
- **Automatic acceptance of AI scopes:** a model-generated proposal cannot authorize itself. A reviewer must approve a named version.
- **A shared Python library imported by all tasks:** it would couple independent deployments and runtimes. The Brain contract keeps Tasks 2 and 3 on HTTP.
- **Claimed model rankings before live runs:** unit tests verify contracts and safety branches but do not establish real quality, speed, or cost. Model comparison remains pending until the configured evaluation runners produce CSVs.
- **Automatic training on raw customer content:** weekly guidance is limited to recurring sanitized correction themes. Raw email text is not copied into a new prompt.

## What breaks

The Brain needs a reachable Postgres service and healthy migrations. Without indexed pages, an answer may abstain. Live query, draft, and scope runs need Claude credentials and cost rates; without them, model calls fail explicitly. Tasks 2 and 3 also depend on the Brain HTTP service and shared API key configuration. Request IDs make one request traceable but do not make retries of an LLM call free or exactly once.

A transcript can be ambiguous, contradictory, or incorrectly timestamped. The pipeline preserves source quotes and asks questions, but a person must resolve them. Semantic diffing can pair similar descriptions imperfectly; reviewers should inspect changed items. Estimates depend on scope assumptions and are not delivery commitments. Autonomy thresholds are configuration values, not proof that a category is safe for every message.

The evaluation cases are fixture-based. Their measured metrics depend on live model outputs, current Brain data, and configured rates. Until those runs exist, EVALS.md marks quality, citation, safety, edit-rate, latency, and cost comparisons as pending.

## Next steps

First, index a reviewed product knowledge set and run the live smoke path. Then run each task’s fixed evaluation cases with two configured model IDs, review failures, and keep their CSVs. A product owner should review the reference labels and estimates before using error metrics. A production deployment would add authenticated reviewer accounts, durable secrets, an email provider with delivery IDs, database backups, retention policy, and monitored service traces.
