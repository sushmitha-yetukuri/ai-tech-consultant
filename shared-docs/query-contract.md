# POST /query contract

Request: `{ "question": str, "top_k"?: int }`

Response:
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
`confidence` stays null until it is calibrated. Source of truth in code: `task1-knowledge-brain/app/models.py`.
