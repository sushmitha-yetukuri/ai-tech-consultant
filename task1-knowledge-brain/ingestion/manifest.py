"""The `pages` manifest: what we know about every URL, and what is left to crawl.

Status flow: pending -> in_progress -> done | failed.  `removed` = gone from the sitemap.
`last_error` starts with "transient:" (worth retrying) or "permanent:" (retry only when the
page's lastmod changes or --retry-permanent is used). On a `done` page it may hold an
informational "skipped: ..." note (page was not an article).
"""
from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime
from typing import AsyncIterator

import asyncpg

from ingestion.models import SitemapEntry, SyncReport

log = logging.getLogger("ingestion.manifest")

_RUN_LOCK_ID = 727_002  # one ingestion run at a time
MASS_REMOVAL_MIN_KNOWN = 10
MASS_REMOVAL_FRACTION = 0.5


class AlreadyRunning(Exception):
    pass


class MassRemovalError(Exception):
    pass


@dataclass(frozen=True)
class PageRow:
    url: str
    lastmod: datetime | None
    content_hash: str | None
    status: str
    attempts: int
    last_error: str | None
    active: bool


def _row(r: asyncpg.Record) -> PageRow:
    return PageRow(r["url"], r["lastmod"], r["content_hash"], r["status"], r["attempts"],
                   r["last_error"], r["active"])


_COLS = "url, lastmod, content_hash, status, attempts, last_error, active"


class ManifestStore:
    def __init__(self, pool: asyncpg.Pool) -> None:
        self._pool = pool

    @asynccontextmanager
    async def run_lock(self) -> AsyncIterator[None]:
        conn = await self._pool.acquire()
        try:
            got = await conn.fetchval("SELECT pg_try_advisory_lock($1)", _RUN_LOCK_ID)
            if not got:
                raise AlreadyRunning("another ingestion run is already active")
            try:
                yield
            finally:
                await conn.execute("SELECT pg_advisory_unlock($1)", _RUN_LOCK_ID)
        finally:
            await self._pool.release(conn)

    async def sync(self, entries: list[SitemapEntry], *,
                   allow_mass_removal: bool = False) -> SyncReport:
        """Compare the sitemap with the manifest. Marks pages new / changed / removed.

        Nothing is written if the sitemap is empty or would remove most known pages
        (that looks like a broken sitemap, not a real clean-up).
        """
        if not entries:
            raise ValueError("refusing to sync an empty sitemap")
        incoming = {e.url: e for e in entries}
        report = SyncReport(total_in_sitemap=len(incoming))
        async with self._pool.acquire() as conn, conn.transaction():
            rows = await conn.fetch("SELECT url, lastmod, status, active FROM pages FOR UPDATE")
            existing = {r["url"]: r for r in rows}
            active_known = {u for u, r in existing.items() if r["active"]}
            removed = sorted(active_known - incoming.keys())
            if (not allow_mass_removal and len(active_known) >= MASS_REMOVAL_MIN_KNOWN
                    and len(removed) > MASS_REMOVAL_FRACTION * len(active_known)):
                raise MassRemovalError(
                    f"sitemap would remove {len(removed)} of {len(active_known)} known pages; "
                    "refusing (pass allow_mass_removal / --allow-mass-removal if intended)")
            to_insert: list[tuple[str, datetime | None]] = []
            to_reset: list[tuple[str, datetime | None]] = []   # changed lastmod -> recrawl
            to_restore: list[tuple[str, datetime | None]] = []
            for url, entry in incoming.items():
                old = existing.get(url)
                if old is None:
                    to_insert.append((url, entry.lastmod))
                    report.new += 1
                elif not old["active"]:
                    to_restore.append((url, entry.lastmod))
                    report.restored += 1
                elif entry.lastmod is not None and entry.lastmod != old["lastmod"]:
                    to_reset.append((url, entry.lastmod))
                    report.changed += 1
                else:
                    report.unchanged += 1
            if to_insert:
                await conn.executemany(
                    "INSERT INTO pages (url, lastmod, status) VALUES ($1, $2, 'pending')", to_insert)
            if to_reset:
                await conn.executemany(
                    "UPDATE pages SET lastmod=$2, status='pending', attempts=0, last_error=NULL, "
                    "updated_at=now() WHERE url=$1", to_reset)
            if to_restore:
                await conn.executemany(
                    "UPDATE pages SET lastmod=COALESCE($2, lastmod), status='pending', active=TRUE, "
                    "attempts=0, last_error=NULL, content_hash=NULL, updated_at=now() WHERE url=$1",
                    to_restore)
            if removed:
                await conn.execute(
                    "UPDATE pages SET status='removed', active=FALSE, updated_at=now() "
                    "WHERE url = ANY($1::text[])", removed)
                # a removed article must stop appearing in answers
                await conn.execute("UPDATE chunks SET active=FALSE WHERE page_url = ANY($1::text[])",
                                   removed)
            report.removed = len(removed)
            report.removed_urls = removed
        return report

    async def reset_in_progress(self) -> int:
        """Pages left `in_progress` by a crashed or interrupted run go back to `pending`."""
        res = await self._pool.execute(
            "UPDATE pages SET status='pending', updated_at=now() WHERE status='in_progress'")
        return int(res.split()[-1])

    async def claim(self, limit: int | None, *, retry_permanent: bool = False) -> list[PageRow]:
        """Pages to crawl: pending first, then transiently-failed ones (permanent only if asked)."""
        rows = await self._pool.fetch(
            f"SELECT {_COLS} FROM pages WHERE active AND ("
            " status IN ('pending','in_progress')"
            " OR (status='failed' AND (last_error LIKE 'transient:%' OR $1))"
            ") ORDER BY (status='failed'), url LIMIT $2", retry_permanent, limit)
        return [_row(r) for r in rows]

    async def mark_in_progress(self, url: str) -> None:
        await self._pool.execute(
            "UPDATE pages SET status='in_progress', updated_at=now() WHERE url=$1", url)

    async def mark_done(self, url: str, *, content_hash: str | None, attempts_used: int,
                        note: str | None = None) -> None:
        await self._pool.execute(
            "UPDATE pages SET status='done', content_hash=COALESCE($2, content_hash), "
            "attempts=attempts+$3, last_error=$4, updated_at=now() WHERE url=$1",
            url, content_hash, attempts_used, note)

    async def mark_failed(self, url: str, *, error: str, permanent: bool, attempts_used: int) -> None:
        label = "permanent" if permanent else "transient"
        await self._pool.execute(
            "UPDATE pages SET status='failed', attempts=attempts+$3, last_error=$2, "
            "updated_at=now() WHERE url=$1",
            url, f"{label}: {error}"[:500], attempts_used)

    async def get(self, url: str) -> PageRow | None:
        r = await self._pool.fetchrow(f"SELECT {_COLS} FROM pages WHERE url=$1", url)
        return _row(r) if r else None

    async def counts(self) -> dict[str, int]:
        rows = await self._pool.fetch("SELECT status, count(*) AS n FROM pages GROUP BY status")
        return {r["status"]: r["n"] for r in rows}

    async def total(self) -> int:
        return int(await self._pool.fetchval("SELECT count(*) FROM pages"))
