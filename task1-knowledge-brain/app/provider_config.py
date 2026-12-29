"""Provider selection shared by Brain entry points."""
import os


def llm_provider() -> str:
    value = os.getenv("LLM_PROVIDER", "anthropic").lower()
    if value not in {"anthropic", "gemini"}:
        raise ValueError("LLM_PROVIDER must be anthropic or gemini")
    return value


def embedding_dimensions() -> int:
    value = int(os.getenv("EMBEDDING_DIMENSIONS", os.getenv("EMBEDDING_DIM", "1024")))
    # pgvector's vector HNSW index supports up to 2,000 dimensions.
    if not 8 <= value <= 2000:
        raise ValueError("EMBEDDING_DIMENSIONS must be between 8 and 2000")
    return value


def selected_model(kind: str, configured: str) -> str:
    if llm_provider() == "anthropic":
        if not configured:
            raise ValueError(f"MODEL_{kind.upper()} must be configured")
        return configured
    fallback = {"fast": "gemini-3.5-flash-lite", "strong": "gemini-3.6-flash"}[kind]
    return configured if configured.startswith("gemini-") else os.getenv(f"GEMINI_MODEL_{kind.upper()}") or fallback
