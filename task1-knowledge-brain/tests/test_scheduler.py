from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from pathlib import Path

import pytest

from ingestion.config import IngestionSettings
from ingestion.manifest import ManifestStore
from ingestion.models import Article, Block, Section, SitemapEntry
from ingestion.sitemap import parse_lastmod, parse_sitemap_xml
from ingestion.storage import ArticleStorage
from retrieval.index import ArticleIndexer
from scheduler.refresh import RefreshScheduler


class TestEmbeddings:
    dimensions = 8

    async def embed(self, text: str) -> list[float]:
        return [0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8]


def article(text: str, content_hash: str, *, url: str = "https://help.example.test/a") -> Article:
    return Article(article_id="page-a", url=url, title="Page A",
        fetched_at=datetime.now(timezone.utc), content_hash=content_hash, word_count=len(text.split()),
        sections=[Section(heading="Settings", level=2, path=["Settings"],
                          blocks=[Block(kind="paragraph", text=text)])])


@pytest.mark.anyio
async def test_rollback_restores_previous_article_file_and_search_chunk(postgres_db, tmp_path):
    data_dir = tmp_path / "articles"
    versions_dir = tmp_path / "versions"
    storage = ArticleStorage(data_dir)
    indexer = ArticleIndexer(postgres_db, TestEmbeddings())
    settings = IngestionSettings(database_url="postgresql://u:p@localhost/db", embedding_dim=8,
                                 sitemap_url="https://help.example.test/sitemap.xml")
    scheduler = RefreshScheduler(postgres_db, settings, data_dir=data_dir,
                                 versions_dir=versions_dir, indexer=indexer)
    old = article("The dashboard opens on the Members tab.", "old-hash")
    storage.write(old)
    scheduler._archive_current_articles(storage, "20260101T000000000000Z")
    await indexer.upsert_article(old)
    new = article("The dashboard opens on the Payments tab.", "new-hash")
    await indexer.upsert_article(new)
    storage.write(new)

    restored = await scheduler.rollback(old.url)

    assert restored.content_hash == "old-hash"
    assert storage.read(old.url).content_hash == "old-hash"
    found = await indexer.search("dashboard Members tab", mode="keyword")
    assert any("Members tab" in item.snippet for item in found)
    assert not any("Payments tab" in item.snippet for item in found)


@pytest.mark.anyio
async def test_fixture_sitemaps_add_edit_delete_and_hide_removed_chunks(postgres_db):
    store = ManifestStore(postgres_db.pool)
    fixture_dir = Path(__file__).resolve().parents[1] / "scheduler" / "fixtures"

    async def apply(name: str):
        kind, pairs = parse_sitemap_xml((fixture_dir / name).read_bytes())
        assert kind == "urlset"
        entries = [SitemapEntry(url=url, lastmod=parse_lastmod(lastmod)) for url, lastmod in pairs]
        return await store.sync(entries)

    first = await apply("sitemap-v1.xml")
    assert first.new == 2 and first.removed == 0
    await store.mark_done("https://help.example.test/b", content_hash="previous", attempts_used=1)
    await postgres_db.pool.execute("INSERT INTO chunks(page_url, text) VALUES($1,$2)",
        "https://help.example.test/b", "previously indexed page")

    second = await apply("sitemap-v2.xml")
    assert second.new == 1 and second.changed == 1 and second.unchanged == 1
    third = await apply("sitemap-v3.xml")
    assert third.changed == 1 and third.removed == 1
    removed = await store.get("https://help.example.test/b")
    assert removed.status == "removed" and not removed.active
    indexer = ArticleIndexer(postgres_db, TestEmbeddings())
    assert await indexer.search("previously indexed page", mode="keyword") == []


def test_eval_cases_cover_required_categories():
    import json

    cases_path = Path(__file__).resolve().parents[1] / "evaluation" / "cases.jsonl"
    cases = [json.loads(line) for line in cases_path.read_text(encoding="utf-8").splitlines() if line]
    assert len(cases) == 25
    categories = {case["category"] for case in cases}
    assert {"direct", "multi_article", "screenshot_only", "unanswerable",
            "deleted_article", "injection_attempt"} <= categories


@pytest.mark.anyio
async def test_daily_loop_starts_and_stops(anyio_backend):
    class CountingScheduler(RefreshScheduler):
        def __init__(self):
            settings = IngestionSettings(database_url="postgresql://u:p@localhost/db")
            super().__init__(object(), settings, interval_seconds=0.01)
            self.calls = 0

        async def run_once(self):
            self.calls += 1

    scheduler = CountingScheduler()
    await scheduler.start()
    await asyncio.sleep(0.025)
    await scheduler.close()
    assert scheduler.calls >= 1
