import os

def embedding_dimensions() -> int:
    return int(os.getenv("EMBEDDING_DIMENSIONS", "1024"))

def selected_model(kind: str, configured: str = "") -> str:
    default = {"fast": "gemini-3.5-flash-lite", "strong": "gemini-3.6-flash"}[kind]
    return os.getenv(f"MODEL_{kind.upper()}") or default
