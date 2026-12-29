"""Idempotent Postgres index operations and vector, keyword, and hybrid search."""
from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Literal, Protocol

from ingestion.models import Article
from retrieval.chunking import ArticleChunk, ChunkSettings, chunk_article
from retrieval.embeddings import EmbeddingProvider

SearchMode = Literal["vector", "keyword", "hybrid"]
_RRF_K = 60


class PoolLike(Protocol):
    def acquire(self): ...


@dataclass(frozen=True)
class SearchResult:
    title: str
    url: str
    snippet: str
    relevance: float
    image_url: str | None = None
    kind: str = "text"


def _pool(db: object) -> PoolLike:
    value = getattr(db, "pool", db)
    if value is None:
        raise RuntimeError("database is not connected")
    return value  # type: ignore[return-value]


def _vector_literal(values: list[float]) -> str:
    return "[" + ",".join(str(value) for value in values) + "]"


class ArticleIndexer:
    def __init__(self, database: object, embeddings: EmbeddingProvider, *,
                 chunk_settings: ChunkSettings | None = None, vision: object | None = None) -> None:
        self.database, self.embeddings = database, embeddings
        self.chunk_settings, self.vision = chunk_settings or ChunkSettings(), vision

    async def upsert_article(self, article: Article) -> bool:
        """Index the article; return False when its stored content hash is unchanged."""
        pool = _pool(self.database)
        async with pool.acquire() as conn:
            async with conn.transaction():
                old = await conn.fetchrow("SELECT content_hash, active FROM pages WHERE url=$1", article.url)
                if old and old["content_hash"] == article.content_hash and old["active"]:
                    return False
                prior_images = await conn.fetch("SELECT heading, text FROM chunks WHERE page_url=$1 AND kind='image'", article.url)
                await conn.execute("""INSERT INTO pages(url, content_hash, status, active, last_error)
                    VALUES($1,$2,'done',TRUE,NULL) ON CONFLICT(url) DO UPDATE SET
                    content_hash=EXCLUDED.content_hash, status='done', active=TRUE, last_error=NULL,
                    updated_at=now()""", article.url, article.content_hash)
                await conn.execute("DELETE FROM chunks WHERE page_url=$1", article.url)
                chunks = chunk_article(article, self.chunk_settings)
                for chunk in chunks:
                    vector = await self.embeddings.embed(f"{chunk.title}\n{chunk.heading}\n{chunk.text}")
                    if len(vector) != self.embeddings.dimensions:
                        raise ValueError("embedding provider returned an unexpected vector size")
                    await conn.execute("""INSERT INTO chunks(page_url, heading, text, kind, image_url, embedding, active)
                        VALUES($1,$2,$3,'text',NULL,$4::vector,TRUE)""", article.url,
                        f"{article.title}\n{chunk.heading}", chunk.text, _vector_literal(vector))
                if self.vision is not None:
                    cache = _ArticleImageCache(prior_images)
                    for ref in article.images:
                        context = f"{ref.context_before}\n{ref.context_after}"
                        described = await self.vision.describe(ref, cache, context)
                        if described is None:
                            continue
                        digest, description = described
                        cache.values[digest] = description
                        body = "\n".join(part for part in (f"Context before: {ref.context_before}" if ref.context_before else "",
                            f"Image description: {description}",
                            f"Context after: {ref.context_after}" if ref.context_after else "") if part)
                        vector = await self.embeddings.embed(f"{article.title}\n{ref.section}\n{body}")
                        heading = f"{article.title}\n[image-hash:{digest}] {' > '.join(ref.section)}"
                        await conn.execute("""INSERT INTO chunks(page_url, heading, text, kind, image_url, embedding, active)
                            VALUES($1,$2,$3,'image',$4,$5::vector,TRUE)""", article.url,
                            heading, body, ref.url, _vector_literal(vector))
        return True

    async def deactivate_article(self, url: str) -> bool:
        async with _pool(self.database).acquire() as conn:
            async with conn.transaction():
                row = await conn.fetchrow("UPDATE pages SET active=FALSE, status='removed', updated_at=now() WHERE url=$1 AND active=TRUE RETURNING url", url)
                await conn.execute("UPDATE chunks SET active=FALSE WHERE page_url=$1", url)
                return row is not None

    async def search(self, query: str, mode: SearchMode = "hybrid", top_k: int = 5) -> list[SearchResult]:
        if mode not in ("vector", "keyword", "hybrid"):
            raise ValueError("mode must be vector, keyword, or hybrid")
        if not query.strip() or top_k < 1:
            return []
        vector: str | None = None
        if mode in ("vector", "hybrid"):
            vector = _vector_literal(await self.embeddings.embed(query, task_type="RETRIEVAL_QUERY"))
        async with _pool(self.database).acquire() as conn:
            vector_rows = []
            keyword_rows = []
            if mode in ("vector", "hybrid"):
                vector_rows = await conn.fetch("""SELECT c.page_url, c.heading, c.text, c.image_url, c.kind,
                    1 - (c.embedding <=> $1::vector) AS score FROM chunks c JOIN pages p ON p.url=c.page_url
                    WHERE c.active AND p.active AND c.embedding IS NOT NULL
                    ORDER BY c.embedding <=> $1::vector LIMIT $2""", vector, top_k)
            if mode in ("keyword", "hybrid"):
                keyword_rows = await conn.fetch("""SELECT c.page_url, c.heading, c.text, c.image_url, c.kind,
                    ts_rank_cd(c.tsv, websearch_to_tsquery('english',$1)) AS score
                    FROM chunks c JOIN pages p ON p.url=c.page_url
                    WHERE c.active AND p.active AND c.tsv @@ websearch_to_tsquery('english',$1)
                    ORDER BY score DESC LIMIT $2""", query, top_k)
        ranked: dict[tuple[str, str, str], tuple[object, float]] = {}
        lists = ([vector_rows] if mode == "vector" else [keyword_rows] if mode == "keyword"
                 else [vector_rows, keyword_rows])
        for rows in lists:
            for rank, row in enumerate(rows, start=1):
                key = (row["page_url"], row["heading"] or "", row["text"])
                prior = ranked.get(key, (row, 0.0))[1]
                ranked[key] = (row, prior + 1.0 / (_RRF_K + rank))
        ordered = sorted(ranked.values(), key=lambda item: item[1], reverse=True)[:top_k]
        if not ordered:
            return []
        peak = ordered[0][1]
        return [SearchResult(title=str(row["heading"] or row["page_url"]).split("\n", 1)[0],
            url=row["page_url"], snippet=row["text"], relevance=score / peak,
            image_url=row["image_url"], kind=row["kind"]) for row, score in ordered]


class _ArticleImageCache:
    def __init__(self, rows: list[object]) -> None:
        self.values: dict[str, str] = {}
        for row in rows:
            heading, text = row["heading"] or "", row["text"]
            marker = "[image-hash:"
            if marker in heading:
                digest = heading.split(marker, 1)[1].split("]", 1)[0]
                if "Image description: " in text:
                    self.values[digest] = text.split("Image description: ", 1)[1].split("\nContext after:", 1)[0]

    async def get(self, image_hash: str) -> str | None:
        return self.values.get(image_hash)

    async def put(self, image_hash: str, description: str) -> None:
        self.values[image_hash] = description


def build_indexer(database: object) -> ArticleIndexer:
    from app.provider_config import embedding_dimensions, llm_provider, selected_model
    dimensions = embedding_dimensions()
    endpoint = os.environ.get("EMBEDDING_API_URL", "")
    model = os.environ.get("EMBEDDING_MODEL", "")
    embedding_provider = os.getenv("EMBEDDING_PROVIDER", "voyage").lower()
    if embedding_provider == "gemini":
        from app.gemini import GeminiEmbeddingProvider
        embeddings = GeminiEmbeddingProvider(api_key=os.getenv("GEMINI_API_KEY", ""),
            model=os.getenv("GEMINI_EMBEDDING_MODEL", "gemini-embedding-001"), dimensions=dimensions, database=database)
    elif embedding_provider == "voyage":
        if not endpoint or not model:
            raise RuntimeError("Set EMBEDDING_API_URL and EMBEDDING_MODEL to index articles")
        from retrieval.embeddings import HttpEmbeddingProvider
        embeddings = HttpEmbeddingProvider(endpoint, model, dimensions, os.environ.get("EMBEDDING_API_KEY"))
    else:
        raise ValueError("EMBEDDING_PROVIDER must be voyage or gemini")
    from multimodal.images import ClaudeVisionDescriber
    provider = llm_provider()
    api_key = os.getenv("GEMINI_API_KEY" if provider == "gemini" else "ANTHROPIC_API_KEY", "")
    configured = os.getenv("MODEL_STRONG", "")
    strong_model = selected_model("strong", configured) if configured or provider == "gemini" else ""
    vision = ClaudeVisionDescriber(api_key=api_key, model=strong_model, database=database,
        provider=provider) if api_key and strong_model else None
    return ArticleIndexer(database, embeddings, vision=vision)


async def index_directory(database: object, directory) -> tuple[int, int]:
    """Index all normalized article JSON files in a directory."""
    indexed = unchanged = 0
    indexer = build_indexer(database)
    for path in sorted(directory.glob("*.json")):
        article = Article.model_validate_json(path.read_text(encoding="utf-8"))
        if await indexer.upsert_article(article):
            indexed += 1
        else:
            unchanged += 1
    return indexed, unchanged
