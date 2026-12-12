"""Sitemap fetch + parse. Supports sitemap indexes and .gz files.

Safety rules: XML with a DOCTYPE/entities is refused (no XML bombs), only http(s) URLs on
allowed hosts are kept, and if any sitemap file fails to load the whole load fails, so a
partial read can never look like "pages were removed".
"""
from __future__ import annotations

import gzip
import io
import logging
import re
from datetime import datetime, timezone
from urllib.parse import urlsplit, urlunsplit

from defusedxml import ElementTree as SafeET
from defusedxml.common import DefusedXmlException
from pydantic import BaseModel

from ingestion.fetcher import FetchError, PoliteFetcher
from ingestion.models import SitemapEntry

log = logging.getLogger("ingestion.sitemap")

MAX_XML_BYTES = 50_000_000
MAX_CHILD_SITEMAPS = 50
MAX_INDEX_DEPTH = 2
MAX_URLS = 200_000
MAX_URL_LENGTH = 2048
_DATE_ONLY = re.compile(r"^\d{4}-\d{2}-\d{2}$")


class SitemapError(Exception):
    pass


class SitemapResult(BaseModel):
    entries: list[SitemapEntry]
    sitemaps_read: int
    invalid_urls: int
    duplicates: int


def normalize_url(raw: str, allowed_hosts: set[str]) -> str | None:
    """Return a clean absolute URL, or None if it is not safe/valid to crawl."""
    text = (raw or "").strip()
    if not text or len(text) > MAX_URL_LENGTH or re.search(r"\s", text):
        return None
    try:
        parts = urlsplit(text)
        host = parts.hostname
        port = parts.port
    except ValueError:
        return None
    if parts.scheme.lower() not in ("http", "https") or not host:
        return None
    if parts.username or parts.password:
        return None
    if host.lower() not in allowed_hosts:
        return None
    scheme = parts.scheme.lower()
    default_port = 443 if scheme == "https" else 80
    netloc = host.lower() if port in (None, default_port) else f"{host.lower()}:{port}"
    return urlunsplit((scheme, netloc, parts.path or "/", parts.query, ""))


def parse_lastmod(raw: str | None) -> datetime | None:
    if not raw or not raw.strip():
        return None
    text = raw.strip()
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)  # date-only and naive values mean UTC
    return dt.astimezone(timezone.utc)


def maybe_gunzip(content: bytes) -> bytes:
    if content[:2] != b"\x1f\x8b":
        return content
    with gzip.GzipFile(fileobj=io.BytesIO(content)) as gz:
        data = gz.read(MAX_XML_BYTES + 1)  # never decompress more than the cap
    if len(data) > MAX_XML_BYTES:
        raise SitemapError("sitemap is too large after decompression")
    return data


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def parse_sitemap_xml(content: bytes) -> tuple[str, list[tuple[str, str | None]]]:
    """Return ("urlset" | "sitemapindex", [(loc, lastmod_text), ...])."""
    if len(content) > MAX_XML_BYTES:
        raise SitemapError("sitemap is too large")
    try:
        root = SafeET.fromstring(content, forbid_dtd=True)
    except (SafeET.ParseError, DefusedXmlException) as exc:
        raise SitemapError(f"sitemap is not safe, valid XML: {exc}") from exc
    kind = _local(root.tag)
    if kind not in ("urlset", "sitemapindex"):
        raise SitemapError(f"unexpected sitemap root element <{kind}>")
    child = "url" if kind == "urlset" else "sitemap"
    items: list[tuple[str, str | None]] = []
    for el in root:
        if _local(el.tag) != child:
            continue
        loc: str | None = None
        lastmod: str | None = None
        for sub in el:
            name = _local(sub.tag)
            if name == "loc":
                loc = (sub.text or "").strip()
            elif name == "lastmod":
                lastmod = (sub.text or "").strip()
        if loc:
            items.append((loc, lastmod))
    return kind, items


async def load_sitemap(
    fetcher: PoliteFetcher, sitemap_url: str, allowed_hosts: set[str]
) -> SitemapResult:
    found: dict[str, SitemapEntry] = {}
    invalid = duplicates = read = 0
    queue: list[tuple[str, int]] = [(sitemap_url, 0)]
    seen: set[str] = set()
    while queue:
        url, depth = queue.pop(0)
        if url in seen:
            continue
        seen.add(url)
        if read >= MAX_CHILD_SITEMAPS:
            raise SitemapError(f"more than {MAX_CHILD_SITEMAPS} sitemap files; refusing to continue")
        try:
            result = await fetcher.fetch(url, accept="xml")
        except FetchError as exc:
            raise SitemapError(f"could not load sitemap {url}: {exc}") from exc
        read += 1
        kind, items = parse_sitemap_xml(maybe_gunzip(result.content))
        if kind == "sitemapindex":
            if depth >= MAX_INDEX_DEPTH:
                raise SitemapError("sitemap index is nested too deeply")
            for loc, _ in items:
                child = normalize_url(loc, allowed_hosts)
                if child is None:
                    invalid += 1
                else:
                    queue.append((child, depth + 1))
            continue
        for loc, lastmod_text in items:
            norm = normalize_url(loc, allowed_hosts)
            if norm is None:
                invalid += 1
                continue
            entry = SitemapEntry(url=norm, lastmod=parse_lastmod(lastmod_text))
            previous = found.get(norm)
            if previous is not None:
                duplicates += 1
                # keep the newest lastmod for a repeated URL
                if entry.lastmod and (previous.lastmod is None or entry.lastmod > previous.lastmod):
                    found[norm] = entry
                continue
            if len(found) >= MAX_URLS:
                raise SitemapError(f"more than {MAX_URLS} URLs in sitemap; refusing to continue")
            found[norm] = entry
    if not found:
        raise SitemapError("sitemap contains no valid URLs on allowed hosts")
    entries = sorted(found.values(), key=lambda e: e.url)
    log.info("sitemap: %d urls from %d file(s), %d invalid, %d duplicates",
             len(entries), read, invalid, duplicates)
    return SitemapResult(entries=entries, sitemaps_read=read, invalid_urls=invalid,
                         duplicates=duplicates)
