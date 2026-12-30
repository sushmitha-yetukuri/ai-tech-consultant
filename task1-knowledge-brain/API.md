# Knowledge Brain API

Base URL: `http://localhost:8000`. Protected endpoints require `x-api-key: $BRAIN_API_KEY`. Set `MODEL_STRONG`, `GEMINI_API_KEY`, `GEMINI_GEMINI_EMBEDDING_MODEL`, `GEMINI_EMBEDDING_MODEL`, `EMBEDDING_DIMENSIONS`, and both `Gemini usage logging` rates for query and expert indexing.

## Health

```sh
curl http://localhost:8000/health
```

## Ask a question

```sh
curl -X POST http://localhost:8000/query \
  -H 'content-type: application/json' -H "x-api-key: $BRAIN_API_KEY" \
  -d '{"question":"How do I change my profile visibility?","top_k":5}'
```

Returns the shared query contract. An unsupported question returns `status: "insufficient_evidence"`, `needs_human: true`, and an `escalation_id`.

## Create an escalation

```sh
curl -X POST http://localhost:8000/escalations \
  -H 'content-type: application/json' -H "x-api-key: $BRAIN_API_KEY" \
  -d '{"question":"Does the export include archived records?","evidence":[]}'
```

## List escalations

```sh
curl 'http://localhost:8000/escalations?status=open' -H "x-api-key: $BRAIN_API_KEY"
```

The status may be `open`, `resolved`, or `rejected`.

## Chat and expert pages

```sh
curl http://localhost:8000/
curl http://localhost:8000/expert
```

These same-origin pages are served by the Brain. Enter the API key in the page to call protected endpoints.

## Resolve and index an expert answer

```sh
curl -X POST http://localhost:8000/escalations/00000000-0000-0000-0000-000000000000/resolve \
  -H 'content-type: application/json' -H "x-api-key: $BRAIN_API_KEY" \
  -d '{"answer":"Archived records are excluded from export."}'
```

The expert answer is stored as an approved version, indexed for retrieval, and appended to the owned escalation eval-case JSONL file. The example UUID is a placeholder; substitute an ID returned by the create endpoint or query response.
