"""Polite HTTP fetching.

- One global rate limit: at most one request start per `delay` seconds across all workers
  (concurrency only lets slow responses overlap). robots.txt Crawl-delay can raise it.
- Retries with exponential backoff + jitter for timeouts, 408, 429 and 5xx. Retry-After is honored.
- 404/410/401/403 and other 4xx are permanent: never retried.
- Redirects are followed by hand, through the same limiter, and must stay on allowed hosts.
- Responses are size-capped and content-type checked.
"""
from __future__ import annotations

import asyncio
import email.utils
import logging
import random
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Awaitable, Callable, Literal
from urllib.parse import urljoin, urlsplit
from urllib.robotparser import RobotFileParser

import httpx

log = logging.getLogger("ingestion.fetcher")

Accept = Literal["html", "xml"]
REDIRECT_STATUSES = {301, 302, 303, 307, 308}
MAX_RETRY_AFTER_SECONDS = 120.0
_TYPES: dict[str, tuple[set[str], str]] = {
    "html": ({"text/html", "application/xhtml+xml"},
             "text/html,application/xhtml+xml;q=0.9,*/*;q=0.1"),
    "xml": ({"application/xml", "text/xml", "application/gzip", "application/x-gzip",
             "application/octet-stream", "text/plain"},
            "application/xml,text/xml,application/gzip;q=0.9,*/*;q=0.1"),
}


class FetchError(Exception):
    def __init__(self, message: str, *, permanent: bool, attempts: int,
                 status_code: int | None = None) -> None:
        super().__init__(message)
        self.permanent = permanent
        self.attempts = attempts  # HTTP requests sent for this URL
        self.status_code = status_code


class RobotsBlocked(FetchError):
    pass


class RobotsUnavailable(Exception):
    """robots.txt could not be read (server error / network). We do not crawl blind."""


class _TooLarge(Exception):
    pass


@dataclass
class FetchResult:
    url: str
    final_url: str
    status_code: int
    content: bytes
    content_type: str
    encoding: str | None
    attempts: int

    @property
    def text(self) -> str:
        try:
            return self.content.decode(self.encoding or "utf-8", errors="replace")
        except LookupError:
            return self.content.decode("utf-8", errors="replace")


@dataclass
class FetcherStats:
    requests: int = 0
    retries: int = 0


@dataclass
class _Raw:
    status: int
    headers: httpx.Headers
    content: bytes
    encoding: str | None


class RateLimiter:
    """Reserve start slots at least `interval` seconds apart (works with many workers)."""

    def __init__(self, interval: float, *, sleep: Callable[[float], Awaitable[None]],
                 monotonic: Callable[[], float]) -> None:
        self.interval = interval
        self._sleep = sleep
        self._mono = monotonic
        self._next = 0.0
        self._lock = asyncio.Lock()

    async def wait(self) -> None:
        async with self._lock:
            now = self._mono()
            pause = max(0.0, self._next - now)
            if pause > 0:
                # Hold the lock while sleeping and schedule from the actual wake time.
                # Otherwise delayed sleepers can bunch up and start back-to-back.
                await self._sleep(pause)
            self._next = self._mono() + self.interval


def parse_retry_after(value: str | None) -> float | None:
    if not value:
        return None
    text = value.strip()
    if text.isdigit():
        return float(text)
    try:
        when = email.utils.parsedate_to_datetime(text)
    except (TypeError, ValueError):
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    return max(0.0, (when - datetime.now(timezone.utc)).total_seconds())


def _type_ok(content_type: str, accept: Accept) -> bool:
    ctype = content_type.split(";")[0].strip().lower()
    if not ctype:
        return True  # some servers omit it
    return ctype in _TYPES[accept][0] or (accept == "xml" and ctype.endswith("+xml"))


@dataclass
class PoliteFetcher:
    client: httpx.AsyncClient
    user_agent: str
    delay_seconds: float = 1.0
    max_retries: int = 4
    backoff_base: float = 1.0
    backoff_cap: float = 60.0
    max_bytes: int = 5_000_000
    allowed_hosts: set[str] = field(default_factory=set)
    total_timeout: float = 60.0
    max_redirects: int = 5
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep
    monotonic: Callable[[], float] = time.monotonic
    jitter: Callable[[], float] = random.random

    def __post_init__(self) -> None:
        self.stats = FetcherStats()
        self._limiter = RateLimiter(self.delay_seconds, sleep=self.sleep, monotonic=self.monotonic)
        self._robots: RobotFileParser | None = None

    # ---- robots.txt -------------------------------------------------------------------

    def robots_allows(self, url: str) -> bool:
        if self._robots is None:
            return True
        return self._robots.can_fetch(self.user_agent, url)

    async def load_robots(self, any_url: str) -> None:
        """Read robots.txt once. 404/410 = allow all, 401/403 = block all, 5xx/network = abort."""
        parts = urlsplit(any_url)
        robots_url = f"{parts.scheme}://{parts.netloc}/robots.txt"
        failures = 0
        hops = 0
        while True:
            await self._limiter.wait()
            self.stats.requests += 1
            reason: str
            try:
                raw = await self._send(robots_url, "xml")
            except (httpx.HTTPError, TimeoutError, _TooLarge) as exc:
                reason = f"{type(exc).__name__}: {exc}"
            else:
                if 200 <= raw.status < 300:
                    rp = RobotFileParser()
                    rp.parse(raw.content.decode(raw.encoding or "utf-8", errors="replace").splitlines())
                    rp.modified()
                    self._apply_robots(rp)
                    return
                if raw.status in REDIRECT_STATUSES and raw.headers.get("location") and hops < self.max_redirects:
                    hops += 1
                    robots_url = urljoin(robots_url, raw.headers["location"])
                    if (urlsplit(robots_url).hostname or "").lower() not in self.allowed_hosts:
                        raise RobotsUnavailable("robots.txt redirects to another host")
                    continue
                if raw.status in (401, 403):
                    rp = RobotFileParser()
                    rp.disallow_all = True
                    rp.modified()
                    self._robots = rp
                    log.warning("robots.txt returned %d: treating the whole site as disallowed", raw.status)
                    return
                if raw.status not in (408, 429) and 400 <= raw.status < 500:
                    rp = RobotFileParser()
                    rp.allow_all = True
                    rp.modified()
                    self._robots = rp
                    log.info("no robots.txt (HTTP %d): nothing is disallowed", raw.status)
                    return
                reason = f"HTTP {raw.status}"
            failures += 1
            if failures > self.max_retries:
                raise RobotsUnavailable(f"could not read robots.txt after {failures} tries ({reason})")
            self.stats.retries += 1
            await self.sleep(self._backoff(failures, None))

    def _apply_robots(self, rp: RobotFileParser) -> None:
        self._robots = rp
        crawl_delay = rp.crawl_delay(self.user_agent)
        if crawl_delay is not None and float(crawl_delay) > self._limiter.interval:
            log.info("robots.txt Crawl-delay %s s is above our delay; using it", crawl_delay)
            self._limiter.interval = float(crawl_delay)

    # ---- fetching ---------------------------------------------------------------------

    def _backoff(self, failures: int, retry_after: float | None) -> float:
        delay = min(self.backoff_cap, self.backoff_base * (2 ** (failures - 1)))
        delay *= 0.5 + 0.5 * self.jitter()  # between 50% and 100%
        if retry_after is not None:
            delay = max(delay, min(retry_after, MAX_RETRY_AFTER_SECONDS))
        return delay

    def _host_ok(self, url: str) -> bool:
        return (urlsplit(url).hostname or "").lower() in self.allowed_hosts

    async def _send(self, url: str, accept: Accept) -> _Raw:
        headers = {"User-Agent": self.user_agent, "Accept": _TYPES[accept][1]}
        async with asyncio.timeout(self.total_timeout):
            async with self.client.stream("GET", url, headers=headers) as resp:
                if not 200 <= resp.status_code < 300:
                    return _Raw(resp.status_code, resp.headers, b"", None)
                declared = resp.headers.get("content-length", "")
                if declared.isdigit() and int(declared) > self.max_bytes:
                    raise _TooLarge()
                chunks: list[bytes] = []
                size = 0
                async for chunk in resp.aiter_bytes():
                    size += len(chunk)
                    if size > self.max_bytes:
                        raise _TooLarge()
                    chunks.append(chunk)
                return _Raw(resp.status_code, resp.headers, b"".join(chunks), resp.charset_encoding)

    async def fetch(self, url: str, accept: Accept = "html") -> FetchResult:
        if not self._host_ok(url):
            raise FetchError("host is not on the allowed list", permanent=True, attempts=0)
        if not self.robots_allows(url):
            raise RobotsBlocked("blocked by robots.txt", permanent=True, attempts=0)
        current = url
        sent = failures = hops = 0
        while True:
            await self._limiter.wait()
            sent += 1
            self.stats.requests += 1
            retry_after: float | None = None
            try:
                raw = await self._send(current, accept)
            except _TooLarge:
                raise FetchError(f"response larger than {self.max_bytes} bytes",
                                 permanent=True, attempts=sent) from None
            except (httpx.TimeoutException, TimeoutError) as exc:
                reason, permanent = f"timeout ({type(exc).__name__})", False
            except httpx.HTTPError as exc:
                reason, permanent = f"network error ({type(exc).__name__}: {exc})", False
            else:
                status = raw.status
                if 200 <= status < 300:
                    ctype = raw.headers.get("content-type", "")
                    if not _type_ok(ctype, accept):
                        raise FetchError(f"unsupported content-type {ctype!r}",
                                         permanent=True, attempts=sent, status_code=status)
                    return FetchResult(url, current, status, raw.content, ctype, raw.encoding, sent)
                if status in REDIRECT_STATUSES and raw.headers.get("location"):
                    hops += 1
                    if hops > self.max_redirects:
                        raise FetchError("too many redirects", permanent=True, attempts=sent,
                                         status_code=status)
                    current = urljoin(current, raw.headers["location"])
                    if not self._host_ok(current):
                        raise FetchError("redirected to a host that is not allowed",
                                         permanent=True, attempts=sent, status_code=status)
                    if not self.robots_allows(current):
                        raise RobotsBlocked("redirect target blocked by robots.txt",
                                            permanent=True, attempts=sent, status_code=status)
                    continue  # a redirect hop is not a failure
                if status in (408, 429) or status >= 500:
                    reason, permanent = f"HTTP {status}", False
                    retry_after = parse_retry_after(raw.headers.get("retry-after"))
                else:
                    raise FetchError(f"HTTP {status}", permanent=True, attempts=sent,
                                     status_code=status)
            failures += 1
            if failures > self.max_retries:
                raise FetchError(f"{reason}; gave up after {failures} tries",
                                 permanent=permanent, attempts=sent)
            self.stats.retries += 1
            pause = self._backoff(failures, retry_after)
            log.info("retry %d/%d for %s in %.1fs (%s)", failures, self.max_retries, url, pause, reason)
            await self.sleep(pause)
