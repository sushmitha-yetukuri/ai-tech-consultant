"""Crawl pending pages: fetch -> parse -> save JSON -> record the result in the manifest.

Each page is isolated: any failure is recorded on that page and the run goes on.
The manifest row is updated after every page, and the JSON file is written *before* the row is
marked done, so a crash can only cause a refetch, never a lost or half-recorded page.
"""
from __future__ import annotations

import asyncio
import logging
import time
from datetime import datetime, timezone
from pathlib import Path

from ingestion.fetcher import FetchError, PoliteFetcher
from ingestion.manifest import ManifestStore, PageRow
from ingestion.models import CrawlReport, article_id_for
from ingestion.parser import parse_page
from ingestion.storage import ArticleStorage

log = logging.getLogger("ingestion.crawler")


class Crawler:
    def __init__(self, store: ManifestStore, fetcher: PoliteFetcher, storage: ArticleStorage,
                 *, concurrency: int = 2, raw_dir: Path | None = None) -> None:
        self._store = store
        self._fetcher = fetcher
        self._storage = storage
        self._concurrency = max(1, concurrency)
        self._raw_dir = raw_dir
        if raw_dir is not None:
            raw_dir.mkdir(parents=True, exist_ok=True)

    async def run(self, *, limit: int | None = None, retry_permanent: bool = False) -> CrawlReport:
        started = time.monotonic()
        rows = await self._store.claim(limit, retry_permanent=retry_permanent)
        report = CrawlReport(selected=len(rows))
        queue: asyncio.Queue[PageRow] = asyncio.Queue()
        for row in rows:
            queue.put_nowait(row)
        done_count = 0

        async def worker() -> None:
            nonlocal done_count
            while True:
                try:
                    row = queue.get_nowait()
                except asyncio.QueueEmpty:
                    return
                await self._process(row, report)
                done_count += 1
                log.info("[%d/%d] %s", done_count, len(rows), row.url)

        async with asyncio.TaskGroup() as group:
            for _ in range(min(self._concurrency, max(1, len(rows)))):
                group.create_task(worker())
        report.requests = self._fetcher.stats.requests
        report.retries = self._fetcher.stats.retries
        report.elapsed_seconds = round(time.monotonic() - started, 2)
        return report

    async def _process(self, row: PageRow, report: CrawlReport) -> None:
        url = row.url
        try:
            await self._store.mark_in_progress(url)
            try:
                result = await self._fetcher.fetch(url)
            except FetchError as exc:
                await self._record_failure(url, str(exc), exc.permanent, exc.attempts, report)
                return
            html = result.text
            if self._raw_dir is not None:
                (self._raw_dir / f"{article_id_for(url)}.html").write_text(html, encoding="utf-8")
            try:
                parsed = parse_page(html, url=url, base_url=result.final_url,
                                    sitemap_lastmod=row.lastmod,
                                    fetched_at=datetime.now(timezone.utc))
            except Exception as exc:  # parser bug: deterministic, so do not auto-retry
                log.exception("parser failed for %s", url)
                await self._record_failure(url, f"parser error: {type(exc).__name__}: {exc}",
                                           True, result.attempts, report)
                return
            if parsed.kind == "thin" or parsed.article is None:
                self._storage.delete(url)  # a page that is no longer an article must not linger
                await self._store.mark_done(url, content_hash=None, attempts_used=result.attempts,
                                            note=f"skipped: {parsed.reason}")
                report.skipped_thin += 1
                log.info("skipped %s (%s)", url, parsed.reason)
                return
            article = parsed.article
            self._storage.write(article)
            await self._store.mark_done(url, content_hash=article.content_hash,
                                        attempts_used=result.attempts)
            report.saved += 1
            if row.content_hash == article.content_hash:
                report.content_unchanged += 1
            else:
                report.content_changed += 1
        except Exception as exc:  # failure isolation: one bad page never stops the run
            log.exception("unexpected error for %s", url)
            try:
                await self._record_failure(url, f"unexpected {type(exc).__name__}: {exc}",
                                           False, 0, report)
            except Exception:
                log.exception("could not record failure for %s", url)

    async def _record_failure(self, url: str, message: str, permanent: bool, attempts: int,
                              report: CrawlReport) -> None:
        await self._store.mark_failed(url, error=message, permanent=permanent,
                                      attempts_used=attempts)
        if permanent:
            report.failed_permanent += 1
        else:
            report.failed_transient += 1
        log.warning("failed (%s) %s: %s", "permanent" if permanent else "transient", url, message)
