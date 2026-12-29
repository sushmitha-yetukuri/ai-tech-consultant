from contextvars import ContextVar

request_id: ContextVar[str | None] = ContextVar("brain_request_id", default=None)
