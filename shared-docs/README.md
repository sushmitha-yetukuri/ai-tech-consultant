# Shared docs

Cross-task contracts and runtime boundaries for the AI Tech Consultant capstone. Tasks 2 and 3 reach Task 1 over HTTP only.

| Service | Port | Language | Health check |
|---|---:|---|---|
| Knowledge Brain | 8000 | Python / FastAPI | `/health` |
| Inbox Agent | 3000 | TypeScript / Next.js | `/api/emails` |
| Meeting to Scope | 8100 | Python / FastAPI | `/` |

See [query-contract.md](query-contract.md) for the request/response schema and request-ID behavior.
