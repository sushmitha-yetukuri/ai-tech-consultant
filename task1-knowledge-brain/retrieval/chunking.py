"""Heading-aware chunking for normalized help-center articles."""
from __future__ import annotations

from dataclasses import dataclass

from ingestion.models import Article, Block


@dataclass(frozen=True)
class ChunkSettings:
    max_chars: int = 1800
    overlap_chars: int = 180

    def __post_init__(self) -> None:
        if self.max_chars < 100 or self.overlap_chars < 0 or self.overlap_chars >= self.max_chars:
            raise ValueError("chunk sizes must satisfy 100 <= max_chars and 0 <= overlap < max_chars")


@dataclass(frozen=True)
class ArticleChunk:
    title: str
    url: str
    heading: str
    text: str
    kind: str = "text"
    image_url: str | None = None
    image_hash: str | None = None


def _block_text(block: Block) -> str:
    if block.kind == "list":
        return "\n".join(f"{i + 1}. {item}" if block.ordered else f"• {item}"
                         for i, item in enumerate(block.items))
    if block.kind == "table":
        # Repeat table headers for each table chunk so cell values remain interpretable.
        header = " | ".join(block.header)
        rows = [" | ".join(row) for row in block.rows]
        return "\n".join(([f"Headers: {header}"] if header else []) + rows)
    if block.kind == "image" and block.image:
        return ""
    return block.text


def chunk_article(article: Article, settings: ChunkSettings | None = None) -> list[ArticleChunk]:
    """Keep list steps and table rows together where possible; split long prose with overlap."""
    options = settings or ChunkSettings()
    chunks: list[ArticleChunk] = []
    for section in article.sections:
        heading = " > ".join(section.path) or article.title
        parts: list[str] = []
        length = 0

        def flush() -> None:
            nonlocal parts, length
            if parts:
                chunks.append(ArticleChunk(article.title, article.url, heading, "\n".join(parts)))
                # Small overlap is limited to prose boundaries; lists and tables are atomic.
                tail = "\n".join(parts)[-options.overlap_chars:] if options.overlap_chars else ""
                parts, length = ([tail] if tail else []), len(tail)

        for block in section.blocks:
            body = _block_text(block).strip()
            if not body:
                continue
            # Preserve ordered procedure steps and table headers as units.
            if block.kind in ("list", "table"):
                if length + len(body) > options.max_chars:
                    flush()
                parts.append(body)
                length += len(body) + 1
                if length >= options.max_chars:
                    flush()
                continue
            remaining = body
            while remaining:
                room = options.max_chars - length
                if len(remaining) <= room:
                    parts.append(remaining)
                    length += len(remaining) + 1
                    remaining = ""
                else:
                    boundary = remaining.rfind(" ", 0, max(1, room))
                    boundary = boundary if boundary > 0 else room
                    parts.append(remaining[:boundary])
                    remaining = remaining[boundary:].lstrip()
                    flush()
        flush()
    return chunks
