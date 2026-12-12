import gzip
from datetime import datetime, timezone

import httpx
import pytest

from conftest import Clock
from ingestion.fetcher import PoliteFetcher
from ingestion.sitemap import (
    SitemapError, load_sitemap, maybe_gunzip, normalize_url, parse_lastmod, parse_sitemap_xml,
)

HOST = "help.example.test"
HOSTS = {HOST}
NS = 'xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"'


def urlset(*rows: str) -> str:
    return f'<?xml version="1.0"?><urlset {NS}>{"".join(rows)}</urlset>'


def url(loc: str, lastmod: str | None = None) -> str:
    lm = f"<lastmod>{lastmod}</lastmod>" if lastmod else ""
    return f"<url><loc>{loc}</loc>{lm}</url>"


def fetcher_for(files: dict[str, bytes]) -> PoliteFetcher:
    def handler(req: httpx.Request) -> httpx.Response:
        body = files.get(req.url.path)
        if body is None:
            return httpx.Response(404)
        return httpx.Response(200, content=body, headers={"content-type": "application/xml"})

    clock = Clock()
    return PoliteFetcher(httpx.AsyncClient(transport=httpx.MockTransport(handler)),
                         user_agent="T/1", delay_seconds=0, max_retries=0, allowed_hosts=HOSTS,
                         sleep=clock.sleep, monotonic=clock.mono)


@pytest.mark.parametrize("raw,expected", [
    (f"https://{HOST}/a/1", f"https://{HOST}/a/1"),
    (f"HTTPS://{HOST.upper()}:443/a/1#frag", f"https://{HOST}/a/1"),
    (f"https://{HOST}", f"https://{HOST}/"),
    (f"http://{HOST}:8080/a?x=1", f"http://{HOST}:8080/a?x=1"),
    ("  " + f"https://{HOST}/a/1" + "  ", f"https://{HOST}/a/1"),
    ("https://other.example.org/a", None),              # foreign host
    ("ftp://help.example.test/a", None),                # scheme
    ("javascript:alert(1)", None),
    (f"https://user:pw@{HOST}/a", None),                # credentials
    (f"https://{HOST}/a b", None),                      # whitespace
    ("", None), ("not a url", None),
    (f"https://{HOST}/" + "a" * 3000, None),            # too long
])
def test_normalize_url(raw, expected):
    assert normalize_url(raw, HOSTS) == expected


def test_parse_lastmod_formats():
    utc = timezone.utc
    assert parse_lastmod("2026-01-05") == datetime(2026, 1, 5, tzinfo=utc)
    assert parse_lastmod("2026-01-05T10:20:30Z") == datetime(2026, 1, 5, 10, 20, 30, tzinfo=utc)
    assert parse_lastmod("2026-01-05T10:20:30+02:00") == datetime(2026, 1, 5, 8, 20, 30, tzinfo=utc)
    assert parse_lastmod("2026-01-05T10:20:30.123Z").microsecond == 123000
    assert parse_lastmod("yesterday") is None and parse_lastmod("") is None and parse_lastmod(None) is None


def test_parse_urlset_handles_namespace_and_missing_lastmod():
    kind, items = parse_sitemap_xml(urlset(url("https://x/a", "2026-01-01"), url("https://x/b")).encode())
    assert kind == "urlset" and items == [("https://x/a", "2026-01-01"), ("https://x/b", None)]


def test_rejects_xml_bombs_and_non_sitemaps():
    bomb = ('<?xml version="1.0"?><!DOCTYPE l [<!ENTITY a "aaaa"><!ENTITY b "&a;&a;&a;&a;">]>'
            f'<urlset {NS}><url><loc>&b;</loc></url></urlset>')
    with pytest.raises(SitemapError):
        parse_sitemap_xml(bomb.encode())
    with pytest.raises(SitemapError):
        parse_sitemap_xml(b"<html><body>nope</body></html>")
    with pytest.raises(SitemapError):
        parse_sitemap_xml(b"<urlset><url>")  # malformed


def test_gunzip_roundtrip_and_passthrough():
    raw = urlset(url("https://x/a")).encode()
    assert maybe_gunzip(gzip.compress(raw)) == raw
    assert maybe_gunzip(raw) == raw


async def test_load_filters_dedupes_and_sorts():
    xml = urlset(
        url(f"https://{HOST}/b", "2026-01-01"),
        url(f"https://{HOST}/a#top", "2026-02-01"),
        url(f"https://{HOST}/a", "2026-03-01"),            # duplicate of /a: newest lastmod wins
        url("https://evil.example.org/x"),                  # foreign host
        url("mailto:someone@example.org"),
    )
    res = await load_sitemap(fetcher_for({"/sitemap.xml": xml.encode()}),
                             f"https://{HOST}/sitemap.xml", HOSTS)
    assert [e.url for e in res.entries] == [f"https://{HOST}/a", f"https://{HOST}/b"]
    assert res.entries[0].lastmod == datetime(2026, 3, 1, tzinfo=timezone.utc)
    assert res.invalid_urls == 2 and res.duplicates == 1


async def test_sitemap_index_with_gzipped_child():
    index = (f'<?xml version="1.0"?><sitemapindex {NS}>'
             f"<sitemap><loc>https://{HOST}/s1.xml</loc></sitemap>"
             f"<sitemap><loc>https://{HOST}/s2.xml.gz</loc></sitemap></sitemapindex>")
    files = {
        "/sitemap.xml": index.encode(),
        "/s1.xml": urlset(url(f"https://{HOST}/a")).encode(),
        "/s2.xml.gz": gzip.compress(urlset(url(f"https://{HOST}/b")).encode()),
    }
    res = await load_sitemap(fetcher_for(files), f"https://{HOST}/sitemap.xml", HOSTS)
    assert [e.url for e in res.entries] == [f"https://{HOST}/a", f"https://{HOST}/b"]
    assert res.sitemaps_read == 3


async def test_a_failing_child_sitemap_fails_the_whole_load():
    index = (f'<?xml version="1.0"?><sitemapindex {NS}>'
             f"<sitemap><loc>https://{HOST}/ok.xml</loc></sitemap>"
             f"<sitemap><loc>https://{HOST}/missing.xml</loc></sitemap></sitemapindex>")
    files = {"/sitemap.xml": index.encode(), "/ok.xml": urlset(url(f"https://{HOST}/a")).encode()}
    with pytest.raises(SitemapError, match="missing.xml"):
        await load_sitemap(fetcher_for(files), f"https://{HOST}/sitemap.xml", HOSTS)


async def test_empty_or_all_invalid_sitemap_is_an_error():
    files = {"/sitemap.xml": urlset(url("https://evil.example.org/x")).encode()}
    with pytest.raises(SitemapError, match="no valid URLs"):
        await load_sitemap(fetcher_for(files), f"https://{HOST}/sitemap.xml", HOSTS)
