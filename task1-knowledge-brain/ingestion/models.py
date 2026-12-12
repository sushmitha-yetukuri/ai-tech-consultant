"""Typed records: sitemap entries, normalized articles, run reports."""
from __future__ import annotations

import hashlib
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

PARSER_VERSION = "1"


def article_id_for(url: str) -> str:
    """Stable id from the URL, so re-crawling a page can never create a second record."""
    return hashlib.sha256(url.encode("utf-8")).hexdigest()[:16]


class SitemapEntry(BaseModel):
    model_config = ConfigDict(frozen=True)

    url: str
    lastmod: datetime | None = None


class ImageRef(BaseModel):
    image_id: str
    url: str
    alt: str = ""
    title: str = ""
    caption: str = ""
    width: int | None = None
    height: int | None = None
    section: list[str] = Field(default_factory=list)  # heading path the image sits under
    context_before: str = ""  # nearest text before the image in the same article
    context_after: str = ""


class Block(BaseModel):
    kind: Literal["paragraph", "list", "table", "code", "quote", "image"]
    text: str = ""  # paragraph / code / quote text
    ordered: bool | None = None  # lists: True = numbered steps
    items: list[str] = Field(default_factory=list)  # lists; nested items are indented 2 spaces
    header: list[str] = Field(default_factory=list)  # tables
    rows: list[list[str]] = Field(default_factory=list)
    image: ImageRef | None = None


class Heading(BaseModel):
    level: int
    text: str


class Section(BaseModel):
    heading: str | None  # None for text before the first heading
    level: int  # 0 for the preamble
    path: list[str]  # ancestor headings + this one
    blocks: list[Block] = Field(default_factory=list)


class Article(BaseModel):
    schema_version: int = 1
    parser_version: str = PARSER_VERSION
    article_id: str
    url: str
    canonical_url: str | None = None
    title: str
    breadcrumbs: list[str] = Field(default_factory=list)
    sitemap_lastmod: datetime | None = None
    page_modified: str | None = None  # as written in the page, if any
    fetched_at: datetime
    content_hash: str
    word_count: int
    truncated: bool = False
    injection_suspected: bool = False  # heuristic flag only; real defense is in the answer prompt
    headings: list[Heading] = Field(default_factory=list)
    sections: list[Section] = Field(default_factory=list)
    images: list[ImageRef] = Field(default_factory=list)


class ParseResult(BaseModel):
    kind: Literal["article", "thin"]
    article: Article | None = None
    reason: str | None = None


class SyncReport(BaseModel):
    new: int = 0
    changed: int = 0
    restored: int = 0
    unchanged: int = 0
    removed: int = 0
    removed_urls: list[str] = Field(default_factory=list)
    total_in_sitemap: int = 0


class CrawlReport(BaseModel):
    selected: int = 0
    saved: int = 0  # article JSON written
    content_changed: int = 0
    content_unchanged: int = 0
    skipped_thin: int = 0
    failed_transient: int = 0
    failed_permanent: int = 0
    requests: int = 0
    retries: int = 0
    elapsed_seconds: float = 0.0
