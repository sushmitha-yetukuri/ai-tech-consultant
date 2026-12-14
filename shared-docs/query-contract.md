# Shared `/query` contract

Tasks 2 and 3 call the Knowledge Brain over HTTP only. The base URL is `BRAIN_URL` (defaults to `http://localhost:8000` locally; Compose service DNS is `http://brain:8000`).

Request: `POST /query`, optional `X-Request-ID` header, and JSON body `{ "question": string, "top_k"?: integer }`.

The Brain echoes a valid supplied ID in both the `X-Request-ID` response header and `request_id` body field. If the header is missing or invalid, the Brain creates an ID. Task 2 stores it with the inbox interaction and returns it from its draft API. Task 3 returns the pipeline ID and each feasibility decision’s `brain_request_id`.

Response body:

```json
{
  "answer": "string",
  "status": "answered | insufficient_evidence",
  "sources": [{"title": "", "url": "", "snippet": "", "relevance": 0.0, "image_url": null}],
  "confidence": null,
  "needs_human": false,
  "escalation_id": null,
  "request_id": "string"
}
```

`confidence` remains null until calibrated. The code contract is in `task1-knowledge-brain/app/models.py`; the Brain is the source of truth for the ID. Authenticated deployments send `x-api-key` using `BRAIN_API_KEY`.
