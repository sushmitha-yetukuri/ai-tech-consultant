from datetime import datetime, timezone

import httpx
import pytest

from conftest import Clock, fixture_html
from ingestion import crawler as crawler_module
from ingestion.crawler import Crawler
from ingestion.fetcher import PoliteFetcher
from ingestion.manifest import ManifestStore
from ingestion.models import SitemapEntry, article_id_for
from ingestion.storage import ArticleStorage

HOST = "help.example.test"
U = {k: f"https://{HOST}/p/{k}" for k in
     ("refund", "logo", "listing", "gone", "flaky", "broken", "injected")}
D1 = datetime(2026, 1, 1, tzinfo=timezone.utc)
D2 = datetime(2026, 2, 1, tzinfo=timezone.utc)


class Site:
    """MockTransport help center with a request log and a few misbehaving pages."""

    def __init__(self):
        self.hits: dict[str, int] = {}
        self.pages = {
            "/p/refund": fixture_html("article_refund.html"),
            "/p/logo": fixture_html("article_divsoup.html"),
            "/p/listing": fixture_html("listing_category.html"),
            "/p/flaky": fixture_html("article_imageonly.html"),
            "/p/injected": fixture_html("article_injection.html"),
        }
        self.flaky_failures_left = 2

    def handler(self, req: httpx.Request) -> httpx.Response:
        path = req.url.path
        self.hits[path] = self.hits.get(path, 0) + 1
        if path == "/p/gone":
            return httpx.Response(404)
        if path == "/p/broken":
            return httpx.Response(500)
        if path == "/p/flaky" and self.flaky_failures_left > 0:
            self.flaky_failures_left -= 1
            return httpx.Response(503)
        if path in self.pages:
            return httpx.Response(200, text=self.pages[path], headers={"content-type": "text/html"})
        return httpx.Response(404)


def build(db, tmp_path, site: Site, **kw):
    clock = Clock()
    fetcher = PoliteFetcher(
        httpx.AsyncClient(transport=httpx.MockTransport(site.handler)), user_agent="T/1",
        delay_seconds=0, max_retries=3, allowed_hosts={HOST}, sleep=clock.sleep,
        monotonic=clock.mono, jitter=lambda: 1.0)
    store = ManifestStore(db.pool)
    storage = ArticleStorage(tmp_path / "articles")
    return Crawler(store, fetcher, storage, concurrency=2, **kw), store, storage, fetcher


async def seed(store, keys, lastmod=D1):
    await store.sync([SitemapEntry(url=U[k], lastmod=lastmod) for k in keys])


async def test_full_run_saves_articles_and_isolates_every_kind_of_failure(db, tmp_path):
    site = Site()
    crawler, store, storage, _ = build(db, tmp_path, site)
    await seed(store, U)
    rep = await crawler.run()

    assert rep.selected == 7
    assert rep.saved == 4          # refund, logo, flaky (image-only), injected
    assert rep.skipped_thin == 1   # category listing
    assert rep.failed_permanent == 1 and rep.failed_transient == 1
    assert storage.count() == 4

    assert (await store.get(U["refund"])).status == "done"
    assert (await store.get(U["refund"])).content_hash
    listing = await store.get(U["listing"])
    assert listing.status == "done" and listing.last_error.startswith("skipped:")
    gone = await store.get(U["gone"])
    assert gone.status == "failed" and gone.last_error == "permanent: HTTP 404"
    broken = await store.get(U["broken"])
    assert broken.status == "failed" and broken.last_error.startswith("transient:")
    assert broken.attempts == 4    # 1 try + 3 retries
    flaky = await store.get(U["flaky"])
    assert flaky.status == "done" and flaky.attempts == 3  # two 503s, then ok
    assert site.hits["/p/gone"] == 1  # permanent: one request only
    assert rep.retries >= 5


async def test_rerun_only_retries_transient_failures_and_never_duplicates(db, tmp_path):
    site = Site()
    crawler, store, storage, _ = build(db, tmp_path, site)
    await seed(store, U)
    await crawler.run()
    files = sorted(p.name for p in storage.directory.glob("*.json"))
    hits_before = dict(site.hits)

    crawler2, _, _, _ = build(db, tmp_path, site)
    rep = await crawler2.run()
    assert rep.selected == 1  # only the transiently failed page
    assert site.hits["/p/refund"] == hits_before["/p/refund"]  # finished pages untouched
    assert site.hits["/p/gone"] == hits_before["/p/gone"]      # permanent failure not retried
    assert sorted(p.name for p in storage.directory.glob("*.json")) == files
    assert await store.total() == 7

    rep3 = await build(db, tmp_path, site)[0].run(retry_permanent=True)
    assert rep3.selected == 2  # now the 404 is retried too


async def test_limit_and_resume_pick_up_where_the_last_run_stopped(db, tmp_path):
    site = Site()
    crawler, store, storage, _ = build(db, tmp_path, site)
    await seed(store, ["refund", "logo", "injected", "flaky"])
    rep = await crawler.run(limit=2)
    assert rep.selected == 2 and storage.count() == 2
    assert (await store.counts()) == {"done": 2, "pending": 2}
    first_hits = dict(site.hits)

    rep = await build(db, tmp_path, site)[0].run()
    assert rep.selected == 2 and storage.count() == 4
    for path in ("/p/flaky", "/p/injected"):  # claimed alphabetically, so done in run one
        assert site.hits[path] == first_hits[path]  # and never fetched again
    assert site.hits["/p/logo"] == 1 and site.hits["/p/refund"] == 1


async def test_changed_lastmod_refetches_only_that_page_and_reports_unchanged_content(db, tmp_path):
    site = Site()
    crawler, store, storage, _ = build(db, tmp_path, site)
    await seed(store, ["refund", "logo"])
    await crawler.run()
    before = dict(site.hits)

    await store.sync([SitemapEntry(url=U["refund"], lastmod=D2), SitemapEntry(url=U["logo"], lastmod=D1)])
    rep = await build(db, tmp_path, site)[0].run()
    assert rep.selected == 1 and rep.content_unchanged == 1 and rep.content_changed == 0
    assert site.hits["/p/refund"] == before["/p/refund"] + 1
    assert site.hits["/p/logo"] == before["/p/logo"]

    site.pages["/p/refund"] = fixture_html("article_refund.html").replace("90 days", "30 days")
    await store.sync([SitemapEntry(url=U["refund"], lastmod=datetime(2026, 3, 1, tzinfo=timezone.utc)),
                      SitemapEntry(url=U["logo"], lastmod=D1)])
    rep = await build(db, tmp_path, site)[0].run()
    assert rep.content_changed == 1
    assert "30 days" in storage.read(U["refund"]).model_dump_json()


async def test_page_that_stops_being_an_article_loses_its_json(db, tmp_path):
    site = Site()
    crawler, store, storage, _ = build(db, tmp_path, site)
    await seed(store, ["refund"])
    await crawler.run()
    assert storage.read(U["refund"]) is not None
    site.pages["/p/refund"] = fixture_html("listing_category.html")
    await store.sync([SitemapEntry(url=U["refund"], lastmod=D2)])
    await build(db, tmp_path, site)[0].run()
    assert storage.read(U["refund"]) is None
    assert (await store.get(U["refund"])).last_error.startswith("skipped:")


async def test_parser_crash_is_recorded_as_permanent_and_does_not_stop_the_run(db, tmp_path, monkeypatch):
    site = Site()
    crawler, store, storage, _ = build(db, tmp_path, site)
    await seed(store, ["refund", "logo"])
    real = crawler_module.parse_page

    def flaky_parser(html, **kw):
        if kw["url"] == U["refund"]:
            raise RuntimeError("boom")
        return real(html, **kw)

    monkeypatch.setattr(crawler_module, "parse_page", flaky_parser)
    rep = await crawler.run()
    assert rep.failed_permanent == 1 and rep.saved == 1
    row = await store.get(U["refund"])
    assert row.status == "failed" and "parser error: RuntimeError: boom" in row.last_error


async def test_raw_html_can_be_saved_for_building_fixtures(db, tmp_path):
    site = Site()
    raw = tmp_path / "raw"
    crawler, store, _, _ = build(db, tmp_path, site, raw_dir=raw)
    await seed(store, ["refund"])
    await crawler.run()
    saved = raw / f"{article_id_for(U['refund'])}.html"
    assert saved.exists() and "How to issue a refund" in saved.read_text()


async def test_json_on_disk_round_trips(db, tmp_path):
    site = Site()
    crawler, store, storage, _ = build(db, tmp_path, site)
    await seed(store, ["refund"])
    await crawler.run()
    art = storage.read(U["refund"])
    assert art.title == "How to issue a refund" and art.sitemap_lastmod == D1
    assert art.content_hash == (await store.get(U["refund"])).content_hash
    assert not list(storage.directory.glob(".tmp-*"))  # no temp files left behind
