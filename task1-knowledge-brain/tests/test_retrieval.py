from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import datetime, timezone

import pytest

from ingestion.models import Article, Block, ImageRef, Section
from retrieval.chunking import ChunkSettings, chunk_article
from retrieval.index import ArticleIndexer


def article(text: str = "A concise guide to account settings and profile options.") -> Article:
    return Article(article_id="article-1", url="https://example.test/help/profile", title="Profile settings",
        fetched_at=datetime.now(timezone.utc), content_hash="hash-1", word_count=len(text.split()),
        sections=[Section(heading="Account", level=2, path=["Account"],
                          blocks=[Block(kind="paragraph", text=text)])])


def test_chunk_article_carries_heading_and_splits_long_content() -> None:
    source = article("word " * 200)
    chunks = chunk_article(source, ChunkSettings(max_chars=200, overlap_chars=20))
    assert len(chunks) > 1
    assert all(chunk.title == "Profile settings" and chunk.heading == "Account" for chunk in chunks)
    assert all(len(chunk.text) <= 220 for chunk in chunks)
    assert chunks[0].text[-10:] in chunks[1].text


def test_chunk_article_keeps_table_headers_with_rows() -> None:
    source = article()
    source.sections[0].blocks = [Block(kind="table", header=["Setting", "Effect"],
        rows=[["Public", "Anyone can view"]])]
    result = chunk_article(source)
    assert "Headers: Setting | Effect" in result[0].text
    assert "Public | Anyone can view" in result[0].text


class FakeEmbedding:
    dimensions = 2

    async def embed(self, text: str, *, task_type: str = "RETRIEVAL_DOCUMENT") -> list[float]:
        return [1.0, 0.0]


class FakeConnection:
    def __init__(self) -> None:
        self.page = None
        self.sql: list[str] = []
        self.fetch_rows = []
        self.prior_images = []
        self.inserted_chunks: list[tuple] = []

    @asynccontextmanager
    async def transaction(self):
        yield

    async def fetchrow(self, sql, *args):
        self.sql.append(sql)
        if sql.startswith("SELECT content_hash"):
            return self.page
        return {"url": args[0]} if sql.startswith("UPDATE pages") and self.page else None

    async def fetch(self, sql, *args):
        self.sql.append(sql)
        if "SELECT heading, text FROM chunks" in sql:
            return self.prior_images
        return self.fetch_rows

    async def execute(self, sql, *args):
        self.sql.append(sql)
        if sql.startswith("INSERT INTO chunks"):
            self.inserted_chunks.append(args)
        if sql.startswith("INSERT INTO pages"):
            self.page = {"content_hash": args[1], "active": True}


class FakePool:
    def __init__(self, connection: FakeConnection) -> None:
        self.connection = connection

    @asynccontextmanager
    async def acquire(self):
        yield self.connection


class FakeVision:
    async def describe(self, image, cache, context=""):
        return "image-sha256", "Advanced Filters shows Region and an Exclude inactive toggle."


@pytest.mark.anyio
async def test_upsert_is_idempotent_and_replaces_old_chunks(anyio_backend) -> None:
    conn = FakeConnection()
    indexer = ArticleIndexer(FakePool(conn), FakeEmbedding())
    assert await indexer.upsert_article(article()) is True
    assert any(sql.startswith("DELETE FROM chunks") for sql in conn.sql)
    inserts = sum(sql.startswith("INSERT INTO chunks") for sql in conn.sql)
    assert inserts == 1
    assert await indexer.upsert_article(article()) is False
    assert sum(sql.startswith("INSERT INTO chunks") for sql in conn.sql) == inserts


@pytest.mark.anyio
async def test_deactivate_marks_chunks_and_page_inactive(anyio_backend) -> None:
    conn = FakeConnection()
    conn.page = {"content_hash": "hash-1", "active": True}
    indexer = ArticleIndexer(FakePool(conn), FakeEmbedding())
    assert await indexer.deactivate_article("https://example.test/help/profile")
    assert any("UPDATE chunks SET active=FALSE" in sql for sql in conn.sql)


@pytest.mark.anyio
async def test_screenshot_only_fact_is_indexed_and_returned_by_search(anyio_backend) -> None:
    source = article("")
    source.sections[0].blocks = []
    source.images = [ImageRef(image_id="screen-1", url="https://example.test/filter.png",
                              section=["Advanced Filters"])]
    conn = FakeConnection()
    indexer = ArticleIndexer(FakePool(conn), FakeEmbedding(), vision=FakeVision())

    assert await indexer.upsert_article(source)
    image_insert = next(row for row in conn.inserted_chunks if row[2].startswith("Image description:"))
    assert "Advanced Filters" in image_insert[1] and "Region" in image_insert[2]
    assert any("'image'" in sql for sql in conn.sql)
    conn.fetch_rows = [{"page_url": source.url, "heading": image_insert[1], "text": image_insert[2],
                        "image_url": image_insert[3], "kind": "image", "score": 1.0}]

    results = await indexer.search("Exclude inactive", mode="keyword")
    assert len(results) == 1
    assert results[0].kind == "image"
    assert "Exclude inactive" in results[0].snippet
    assert results[0].image_url == "https://example.test/filter.png"
