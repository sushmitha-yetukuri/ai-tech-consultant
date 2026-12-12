"""CLI:  python -m ingestion.run [--limit N] [--resume] [--sync-only] ...

Normal run : read sitemap -> update the manifest (new/changed/removed) -> crawl pending pages.
--resume   : skip the sitemap, just continue what the manifest still lists as unfinished.
Both are safe to repeat: finished pages are never fetched again unless their lastmod changes.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import logging
import sys
from pathlib import Path

import httpx

from app.config import MIGRATIONS_DIR
from app.db import PostgresDatabase
from ingestion.config import IngestionSettings
from ingestion.crawler import Crawler
from ingestion.fetcher import PoliteFetcher, RobotsUnavailable
from ingestion.manifest import AlreadyRunning, ManifestStore, MassRemovalError
from ingestion.sitemap import SitemapError, load_sitemap
from ingestion.storage import ArticleStorage

log = logging.getLogger("ingestion")


def build_arg_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="python -m ingestion.run",
                                description="Polite, resumable help-center crawler.")
    p.add_argument("--limit", type=int, default=None, help="crawl at most N pages this run")
    p.add_argument("--resume", action="store_true",
                   help="do not read the sitemap; continue unfinished pages from the manifest")
    p.add_argument("--sync-only", action="store_true",
                   help="update the manifest from the sitemap and stop (no page fetches)")
    p.add_argument("--retry-permanent", action="store_true",
                   help="also retry pages that failed permanently (404, 403, parser errors)")
    p.add_argument("--allow-mass-removal", action="store_true",
                   help="allow a sitemap that drops more than half of the known pages")
    p.add_argument("--save-raw", type=Path, default=None, metavar="DIR",
                   help="also save each fetched page's raw HTML (handy for making test fixtures)")
    p.add_argument("--data-dir", type=Path, default=None, help="where article JSON is written")
    p.add_argument("-v", "--verbose", action="store_true")
    return p


async def amain(args: argparse.Namespace) -> int:
    settings = IngestionSettings()  # type: ignore[call-arg]
    data_dir = args.data_dir or settings.data_dir
    db = PostgresDatabase(settings.database_url, MIGRATIONS_DIR, settings.embedding_dim)
    try:
        await db.connect(attempts=3, delay=1.0)
    except RuntimeError as exc:
        hint = ""
        if "@db:" in settings.database_url:
            hint = " (DATABASE_URL points at host 'db', which only exists inside docker; use localhost)"
        print(f"error: {exc}{hint}", file=sys.stderr)
        return 1
    store = ManifestStore(db.pool)  # type: ignore[arg-type]
    try:
        await db.migrate()  # no-op when the Brain already did it
        async with store.run_lock():
            return await _run(args, settings, store, ArticleStorage(data_dir))
    except AlreadyRunning as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    finally:
        try:
            await store.reset_in_progress()  # an interrupted page goes back to pending
        except Exception:
            pass
        await db.close()


async def _run(args: argparse.Namespace, settings: IngestionSettings, store: ManifestStore,
               storage: ArticleStorage) -> int:
    await store.reset_in_progress()  # leftovers from a crashed run
    allowed = settings.allowed_hosts()
    async with httpx.AsyncClient(
        timeout=httpx.Timeout(settings.timeout_seconds), follow_redirects=False,
        limits=httpx.Limits(max_connections=settings.concurrency * 2),
    ) as client:
        fetcher = PoliteFetcher(
            client, user_agent=settings.user_agent, delay_seconds=settings.delay_seconds,
            max_retries=settings.max_retries, backoff_base=settings.backoff_base_seconds,
            backoff_cap=settings.backoff_cap_seconds, max_bytes=settings.max_page_bytes,
            allowed_hosts=allowed, total_timeout=settings.timeout_seconds * 3)
        try:
            await fetcher.load_robots(settings.sitemap_url)
        except RobotsUnavailable as exc:
            print(f"error: {exc}. Not crawling blind; try again later.", file=sys.stderr)
            return 1

        summary: dict[str, object] = {}
        if args.resume:
            if await store.total() == 0:
                print("error: nothing to resume (manifest is empty). Run without --resume first.",
                      file=sys.stderr)
                return 1
        else:
            try:
                sitemap = await load_sitemap(fetcher, settings.sitemap_url, allowed)
                sync = await store.sync(sitemap.entries, allow_mass_removal=args.allow_mass_removal)
            except (SitemapError, MassRemovalError) as exc:
                print(f"error: {exc}", file=sys.stderr)
                return 1
            for url in sync.removed_urls:
                storage.delete(url)  # removed article must not be indexed again
            summary["sitemap"] = sync.model_dump(exclude={"removed_urls"})
            log.info("sitemap synced: %s", summary["sitemap"])

        if not args.sync_only:
            crawler = Crawler(store, fetcher, storage, concurrency=settings.concurrency,
                              raw_dir=args.save_raw)
            report = await crawler.run(limit=args.limit, retry_permanent=args.retry_permanent)
            summary["crawl"] = report.model_dump()
        summary["manifest"] = await store.counts()
        summary["article_files"] = storage.count()
        print(json.dumps(summary, indent=2, default=str))
        return 0


def main(argv: list[str] | None = None) -> int:
    args = build_arg_parser().parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    try:
        return asyncio.run(amain(args))
    except KeyboardInterrupt:
        print("interrupted; unfinished pages will resume next run", file=sys.stderr)
        return 130


if __name__ == "__main__":
    sys.exit(main())
