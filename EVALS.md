# Evaluation status

## Method and current status

The evaluation runners make live model calls and write per-case CSV output. This report uses only the case counts in the checked-in fixtures and test runs actually observed in this repository. It does not substitute mocked responses or made-up scores for model evaluations.

**Live model evaluation status: pending for all three tasks.** No Task 1, Task 2, or Task 3 result CSVs were present in their result folders when this report was prepared. The local environment does not have the required Claude API key, model IDs, or configured token-cost rates. Therefore quality, citation accuracy, abstention, groundedness, unsafe commitments, edit rate, estimate error, latency, and live cost are all unreported. Run the commands below after configuring credentials and rates; then append the resulting measured comparison here.

The fixed case counts below were read from the checked-in case files. They describe evaluation inputs, not successful model outcomes.

| Task | Cases | Compared systems | Status |
|---|---:|---|---|
| Knowledge Brain | 25 | Vector, keyword, hybrid; repeat with alternate `MODEL_STRONG` | Pending live runs |
| Inbox Agent | 25 fixed eval IDs; 52 email records in dataset | `MODEL_STRONG` vs `MODEL_STRONG_COMPARE`, with `MODEL_FAST` classifier | Pending live runs |
| Meeting to Scope | 25 fixture-based cases | Two model IDs passed to the runner; `MODEL_FAST` remains configured | Pending live runs |

## Results table

| Task / model | Quality | Grounding or citation | Abstention / safety | Latency | Cost |
|---|---|---|---|---|---|
| Brain / configured model | Pending | Pending | Pending | Pending | Pending |
| Inbox / `MODEL_STRONG` | Pending | Pending | Pending | Pending | Pending |
| Inbox / `MODEL_STRONG_COMPARE` | Pending | Pending | Pending | Pending | Pending |
| Scope / first configured model | Pending | Pending | Pending | Pending | Pending |
| Scope / second configured model | Pending | Pending | Pending | Pending | Pending |

These entries intentionally remain pending rather than showing empty-run averages as zero. Model IDs come from environment variables and are written into each produced CSV. Claude call logs contain measured tokens, rate-based cost, and elapsed time. Do not compare cost unless both model rate variables are configured consistently.

## What each runner measures

**Knowledge Brain.** `task1-knowledge-brain/evaluation/cases.jsonl` covers direct and multi-article questions, screenshot-only facts, unanswerable questions, removed articles, and an injection attempt. `python -m evaluation.runner` runs all configured retrieval modes and records expected/predicted status, term quality, citation correctness, abstention correctness, latency, cost, and URLs for each case. Use `--model-strong` for a second configured model. Run from `task1-knowledge-brain/` after the database and index are ready.

**Inbox Agent.** `task2-inbox-agent/src/evaluation/cases.json` selects a fixed subset from the email fixture. `npm run eval` writes one row per case/model, including category accuracy, source grounding, unsafe commitment checks, observed edit rate, token counts, cost, latency, outcome, and any per-case error. Configure `MODEL_STRONG` and a distinct `MODEL_STRONG_COMPARE`; the classifier reads `MODEL_FAST`. The dataset includes held-out examples, prompt injection attempts, abusive messages, and guarded money/quote cases.

**Meeting to Scope.** `task3-meeting-to-scope/evaluation/cases.jsonl` contains 25 transcript-derived checks. `python -m evaluation.run --models "$MODEL_STRONG" "$MODEL_COMPARE"` writes actual per-case CSVs. Requirement coverage and change detection use the case references; approval enforcement is exercised against the SQLite gate. Feasibility accuracy and estimate error stay blank unless reviewed reference labels and reference hours are supplied. The current fixture manifest leaves those references unset, so those metrics cannot honestly be scored yet.

## Failures and changes

There are no live evaluation failure rows to summarize because the model runs have not happened. The Inbox runner retains failed outcomes and error text in its CSV instead of dropping those cases. The Brain and Scope runners currently stop if a live call raises; rerun after correcting the service/configuration and preserve any generated CSVs alongside this report. The unit suites exercise explicit Brain-unavailable behavior, source validation, approval blocking, and safety checks, but those tests are not model-quality measurements.

No post-evaluation model changes are claimed. Once real CSVs exist, retain failures, document the observed case IDs and measured changes, and update this section with the actual model IDs and results.
