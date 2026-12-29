from contextvars import ContextVar

request_id: ContextVar[str | None] = ContextVar("scope_request_id", default=None)
