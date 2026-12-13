## Part 4: Brain chat and expert review

Open `/` for the chat page or `/expert` for the review queue. Both pages send `x-api-key` from the browser session to the Brain API. `/query` uses hybrid retrieval and asks Claude to answer only from untrusted evidence, with validated source IDs and a bounded JSON retry. Abstentions create an escalation; resolving a case stores an approved version, indexes its answer, and appends the reviewed example to `app/escalation/eval_cases.jsonl`.
