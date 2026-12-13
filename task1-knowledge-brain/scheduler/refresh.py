"""Daily sitemap refresh, article indexing, run status, and per-page rollback."""
from __future__ import annotations

import asyncio
import logging
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx
from pydantic import BaseModel, Field

from ingestion.config import DEFAULT_DATA_DIR, IngestionSettings
from ingestion.crawler import Crawler
from ingestion.fetcher import PoliteFetcher, RobotsUnavailable
from ingestion.manifest import AlreadyRunning, ManifestStore, MassRemovalError
from ingestion.models import Article, article_id_for
from ingestion.storage import ArticleStorage
from ingestion.sitemap import SitemapError, load_sitemap
from retrieval.index import ArticleIndexer, build_indexer

log = logging.getLogger("brain.scheduler")


class RefreshReport(BaseModel):
    added: int = 0
    updated: int = 0
    removed: int = 0
    failed: int = 0
    details: list[str] = Field(default_factory=list)


class RefreshStatus(BaseModel):
    running: bool
    last_started: datetime | None = None
    last_finished: datetime | None = None
    last_report: RefreshReport | None = None
    last_error: str | None = None
    manifest_counts: dict[str, int] = Field(default_factory=dict)


class RollbackNotFound(Exception):
    pass


class NoPreviousVersion(Exception):
    pass


class RefreshScheduler:
    """Runs once per day after startup and supports a manual refresh request."""

    def __init__(self, database: object, settings: IngestionSettings | None = None, *,
                 data_dir: Path | None = None, versions_dir: Path | None = None,
                 indexer: ArticleIndexer | None = None, interval_seconds: float = 86_400) -> None:
        if interval_seconds <= 0:
            raise ValueError("interval_seconds must be positive")
        self.database = database
        self.settings = settings or IngestionSettings()  # type: ignore[call-arg]
        self.data_dir = Path(data_dir or self.settings.data_dir or DEFAULT_DATA_DIR)
        self.versions_dir = Path(versions_dir or Path(__file__).with_name("versions"))
        self.indexer = indexer
        self.interval_seconds = interval_seconds
        self._lock = asyncio.Lock()
        self._task: asyncio.Task[None] | None = None
        self._running = False
        self._last_started: datetime | None = None
        self._last_finished: datetime | None = None
        self._last_report: RefreshReport | None = None
        self._last_error: str | None = None

    async def start(self) -> None:
        if self._task is None:
            self._task = asyncio.create_task(self._daily_loop(), name="brain-daily-refresh")

    async def close(self) -> None:
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None

    async def _daily_loop(self) -> None:
        while True:
            await asyncio.sleep(self.interval_seconds)
            try:
                await self.run_once()
            except Exception:
                log.exception("scheduled refresh failed")

    async def status(self) -> RefreshStatus:
        counts = await ManifestStore(self._pool()).counts()
        return RefreshStatus(running=self._running, last_started=self._last_started,
            last_finished=self._last_finished, last_report=self._last_report,
            last_error=self._last_error, manifest_counts=counts)

    async def run_once(self) -> RefreshReport:
        async with self._lock:
            self._running = True
            self._last_started = datetime.now(timezone.utc)
            self._last_error = None
            try:
                report = await self._run_refresh()
                self._last_report = report
                return report
            except (AlreadyRunning, MassRemovalError, SitemapError, RobotsUnavailable, RuntimeError, OSError) as exc:
                self._last_error = f"{type(exc).__name__}: {exc}"
                report = RefreshReport(failed=1, details=[self._last_error])
                self._last_report = report
                return report
            finally:
                self._last_finished = datetime.now(timezone.utc)
                self._running = False

    async def _run_refresh(self) -> RefreshReport:
        store = ManifestStore(self._pool())
        storage = ArticleStorage(self.data_dir)
        async with store.run_lock():
            await store.reset_in_progress()
            allowed = self.settings.allowed_hosts()
            async with httpx.AsyncClient(
                timeout=httpx.Timeout(self.settings.timeout_seconds), follow_redirects=False,
                limits=httpx.Limits(max_connections=self.settings.concurrency * 2),
            ) as client:
                fetcher = PoliteFetcher(client, user_agent=self.settings.user_agent,
                    delay_seconds=self.settings.delay_seconds, max_retries=self.settings.max_retries,
                    backoff_base=self.settings.backoff_base_seconds,
                    backoff_cap=self.settings.backoff_cap_seconds,
                    max_bytes=self.settings.max_page_bytes, allowed_hosts=allowed,
                    total_timeout=self.settings.timeout_seconds * 3)
                await fetcher.load_robots(self.settings.sitemap_url)
                sitemap = await load_sitemap(fetcher, self.settings.sitemap_url, allowed)
                run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
                prior_hashes = self._archive_current_articles(storage, run_id)
                sync = await store.sync(sitemap.entries)
                for url in sync.removed_urls:
                    storage.delete(url)
                crawl = await Crawler(store, fetcher, storage,
                    concurrency=self.settings.concurrency).run()
            report = RefreshReport(added=sync.new + sync.restored, updated=sync.changed,
                removed=sync.removed,
                failed=crawl.failed_transient + crawl.failed_permanent)
            article_paths = sorted(self.data_dir.glob("*.json"))
            if article_paths:
                try:
                    indexer = self._get_indexer()
                except Exception as exc:
                    log.exception("could not initialize the article indexer")
                    report.failed += len(article_paths)
                    report.details.append(f"indexer setup {type(exc).__name__}: {exc}")
                    return report
                for path in article_paths:
                    try:
                        article = Article.model_validate_json(path.read_text(encoding="utf-8"))
                        indexed_before = await self._pool().fetchval(
                            "SELECT EXISTS(SELECT 1 FROM chunks WHERE page_url=$1 AND active=TRUE)", article.url)
                        if prior_hashes.get(article.url) != article.content_hash or not indexed_before:
                            # The crawler records the new content hash before the vector index is updated.
                            # Clear it when content changed so ArticleIndexer knows it must replace chunks.
                            await self._pool().execute("UPDATE pages SET content_hash=NULL WHERE url=$1", article.url)
                        await indexer.upsert_article(article)
                    except Exception as exc:
                        log.exception("could not index refreshed article %s", path)
                        report.failed += 1
                        report.details.append(f"index {path.name} {type(exc).__name__}: {exc}")
            return report

    def _archive_current_articles(self, storage: ArticleStorage, run_id: str) -> dict[str, str]:
        content_hashes: dict[str, str] = {}
        for path in sorted(self.data_dir.glob("*.json")):
            article = Article.model_validate_json(path.read_text(encoding="utf-8"))
            content_hashes[article.url] = article.content_hash
            folder = self.versions_dir / article_id_for(article.url)
            previous_versions = sorted(folder.glob("*.json")) if folder.exists() else []
            if previous_versions:
                newest = Article.model_validate_json(previous_versions[-1].read_text(encoding="utf-8"))
                if newest.content_hash == article.content_hash:
                    continue
            folder.mkdir(parents=True, exist_ok=True)
            target = folder / f"{run_id}-{article.content_hash}.json"
            shutil.copyfile(path, target)
        return content_hashes

    async def rollback(self, url: str) -> Article:
        async with self._lock:
            self._running = True
            try:
                return await self._rollback(url)
            finally:
                self._running = False

    async def _rollback(self, url: str) -> Article:
        store = ManifestStore(self._pool())
        row = await store.get(url)
        if row is None:
            raise RollbackNotFound(url)
        storage = ArticleStorage(self.data_dir)
        current = storage.read(url)
        run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
        if current is not None:
            self._archive_current_articles(storage, run_id)
        folder = self.versions_dir / article_id_for(url)
        versions = sorted(folder.glob("*.json")) if folder.exists() else []
        if not versions:
            raise NoPreviousVersion(url)
        current_hash = current.content_hash if current is not None else None
        candidates = [path for path in versions if Article.model_validate_json(
            path.read_text(encoding="utf-8")).content_hash != current_hash]
        selected = (candidates or versions)[-1]
        previous = Article.model_validate_json(selected.read_text(encoding="utf-8"))
        indexer = self._get_indexer()
        await indexer.upsert_article(previous)
        storage.write(previous)
        await self._pool().execute("""UPDATE pages SET lastmod=$2, content_hash=$3, status='done',
            active=TRUE, attempts=0, last_error=NULL, updated_at=now() WHERE url=$1""",
            url, previous.sitemap_lastmod, previous.content_hash)
        return previous

    def _get_indexer(self) -> ArticleIndexer:
        if self.indexer is None:
            self.indexer = build_indexer(self.database)
        return self.indexer

    def _pool(self) -> Any:
        pool = getattr(self.database, "pool", self.database)
        if pool is None:
            raise RuntimeError("database is not connected")
        return pool
