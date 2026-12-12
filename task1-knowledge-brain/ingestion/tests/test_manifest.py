from datetime import datetime, timezone

import pytest

from ingestion.manifest import AlreadyRunning, ManifestStore, MassRemovalError
from ingestion.models import SitemapEntry

D1 = datetime(2026, 1, 1, tzinfo=timezone.utc)
D2 = datetime(2026, 2, 1, tzinfo=timezone.utc)


def entries(*pairs):
    return [SitemapEntry(url=u, lastmod=d) for u, d in pairs]


async def test_first_sync_marks_everything_new_and_pending(db):
    store = ManifestStore(db.pool)
    rep = await store.sync(entries(("https://h/a", D1), ("https://h/b", None)))
    assert (rep.new, rep.changed, rep.unchanged, rep.removed) == (2, 0, 0, 0)
    assert await store.counts() == {"pending": 2}


async def test_resync_is_idempotent_and_detects_change_by_lastmod(db):
    store = ManifestStore(db.pool)
    await store.sync(entries(("https://h/a", D1), ("https://h/b", D1)))
    for u in ("https://h/a", "https://h/b"):
        await store.mark_done(u, content_hash="x", attempts_used=1)
    same = await store.sync(entries(("https://h/a", D1), ("https://h/b", D1)))
    assert (same.new, same.changed, same.unchanged) == (0, 0, 2)
    assert await store.counts() == {"done": 2}  # untouched

    changed = await store.sync(entries(("https://h/a", D2), ("https://h/b", D1)))
    assert (changed.changed, changed.unchanged) == (1, 1)
    assert (await store.get("https://h/a")).status == "pending"
    assert (await store.get("https://h/b")).status == "done"
    assert await store.total() == 2  # never duplicates


async def test_missing_lastmod_does_not_trigger_recrawl_or_wipe_stored_value(db):
    store = ManifestStore(db.pool)
    await store.sync(entries(("https://h/a", D1)))
    await store.mark_done("https://h/a", content_hash="x", attempts_used=1)
    rep = await store.sync(entries(("https://h/a", None)))
    assert rep.unchanged == 1
    row = await store.get("https://h/a")
    assert row.status == "done" and row.lastmod == D1


async def test_removed_pages_are_deactivated_and_their_chunks_hidden(db):
    store = ManifestStore(db.pool)
    await store.sync(entries(("https://h/a", D1), ("https://h/b", D1)))
    await db.pool.execute("INSERT INTO chunks (page_url, text) VALUES ('https://h/b', 'old text')")
    rep = await store.sync(entries(("https://h/a", D1)))
    assert rep.removed == 1 and rep.removed_urls == ["https://h/b"]
    row = await store.get("https://h/b")
    assert row.status == "removed" and row.active is False
    assert await db.pool.fetchval("SELECT active FROM chunks WHERE page_url='https://h/b'") is False
    # removed pages are never claimed for crawling
    assert [r.url for r in await store.claim(None)] == ["https://h/a"]


async def test_page_that_comes_back_is_restored_and_recrawled(db):
    store = ManifestStore(db.pool)
    await store.sync(entries(("https://h/a", D1), ("https://h/b", D1)))
    await store.mark_done("https://h/b", content_hash="old", attempts_used=1)
    await store.sync(entries(("https://h/a", D1)))
    rep = await store.sync(entries(("https://h/a", D1), ("https://h/b", D1)))
    assert rep.restored == 1
    row = await store.get("https://h/b")
    assert row.active and row.status == "pending" and row.content_hash is None


async def test_empty_sitemap_and_mass_removal_are_refused_without_changes(db):
    store = ManifestStore(db.pool)
    with pytest.raises(ValueError):
        await store.sync([])
    urls = [(f"https://h/{i}", D1) for i in range(12)]
    await store.sync(entries(*urls))
    with pytest.raises(MassRemovalError):
        await store.sync(entries(*urls[:3]))  # would drop 9 of 12
    assert await store.counts() == {"pending": 12}  # nothing changed
    rep = await store.sync(entries(*urls[:3]), allow_mass_removal=True)
    assert rep.removed == 9


async def test_claim_order_and_failure_rules(db):
    store = ManifestStore(db.pool)
    await store.sync(entries(*[(f"https://h/{c}", D1) for c in "abcdef"]))
    await store.mark_done("https://h/a", content_hash="x", attempts_used=1)
    await store.mark_failed("https://h/b", error="HTTP 503", permanent=False, attempts_used=5)
    await store.mark_failed("https://h/c", error="HTTP 404", permanent=True, attempts_used=1)
    await store.mark_in_progress("https://h/d")  # crashed mid-page
    got = [r.url for r in await store.claim(None)]
    # pending/in_progress first, then transient failures; done + permanent excluded
    assert got == ["https://h/d", "https://h/e", "https://h/f", "https://h/b"]
    assert [r.url for r in await store.claim(2)] == ["https://h/d", "https://h/e"]
    assert "https://h/c" in [r.url for r in await store.claim(None, retry_permanent=True)]
    b = await store.get("https://h/b")
    assert b.last_error == "transient: HTTP 503" and b.attempts == 5


async def test_changed_lastmod_gives_a_permanently_failed_page_another_chance(db):
    store = ManifestStore(db.pool)
    await store.sync(entries(("https://h/a", D1)))
    await store.mark_failed("https://h/a", error="HTTP 404", permanent=True, attempts_used=1)
    assert await store.claim(None) == []
    await store.sync(entries(("https://h/a", D2)))
    assert [r.url for r in await store.claim(None)] == ["https://h/a"]
    assert (await store.get("https://h/a")).attempts == 0


async def test_reset_in_progress_after_a_crash(db):
    store = ManifestStore(db.pool)
    await store.sync(entries(("https://h/a", D1), ("https://h/b", D1)))
    await store.mark_in_progress("https://h/a")
    assert await store.reset_in_progress() == 1
    assert await store.counts() == {"pending": 2}


async def test_only_one_run_at_a_time(db):
    first, second = ManifestStore(db.pool), ManifestStore(db.pool)
    async with first.run_lock():
        with pytest.raises(AlreadyRunning):
            async with second.run_lock():
                pass
    async with second.run_lock():  # released after the first finished
        pass
