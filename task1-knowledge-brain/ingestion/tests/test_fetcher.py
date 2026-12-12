import asyncio
import time

import httpx
import pytest

from conftest import Clock
from ingestion.fetcher import (
    FetchError, PoliteFetcher, RateLimiter, RobotsBlocked, RobotsUnavailable, parse_retry_after,
)

HOST = "help.example.test"
URL = f"https://{HOST}/a/1"
HTML = "<html><body>ok</body></html>"


def make(handler, clock: Clock | None = None, **kw):
    clock = clock or Clock()
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    opts = dict(user_agent="TestBot/1.0", delay_seconds=0, max_retries=4, backoff_base=1.0,
                backoff_cap=60.0, allowed_hosts={HOST}, sleep=clock.sleep,
                monotonic=clock.mono, jitter=lambda: 1.0)
    opts.update(kw)
    return PoliteFetcher(client, **opts), clock


def html_response(status=200, **kw):
    return httpx.Response(status, text=HTML, headers={"content-type": "text/html"}, **kw)


async def test_retries_503_with_exponential_backoff_then_succeeds():
    calls = []

    def handler(req):
        calls.append(req.url.path)
        return html_response() if len(calls) == 3 else httpx.Response(503)

    f, clock = make(handler)
    res = await f.fetch(URL)
    assert res.attempts == 3 and len(calls) == 3
    assert clock.sleeps == [1.0, 2.0]  # base * 2**(n-1)
    assert f.stats.retries == 2


async def test_backoff_is_capped_and_gives_up_as_transient():
    f, clock = make(lambda r: httpx.Response(500), backoff_cap=3.0, max_retries=4)
    with pytest.raises(FetchError) as err:
        await f.fetch(URL)
    assert clock.sleeps == [1.0, 2.0, 3.0, 3.0]
    assert err.value.permanent is False and err.value.attempts == 5


@pytest.mark.parametrize("status", [404, 410, 403, 401, 400])
async def test_permanent_statuses_are_never_retried(status):
    calls = []
    f, clock = make(lambda r: (calls.append(1), httpx.Response(status))[1])
    with pytest.raises(FetchError) as err:
        await f.fetch(URL)
    assert len(calls) == 1 and clock.sleeps == []
    assert err.value.permanent is True and err.value.status_code == status


async def test_429_honors_retry_after():
    seq = iter([httpx.Response(429, headers={"retry-after": "7"}), html_response()])
    f, clock = make(lambda r: next(seq))
    await f.fetch(URL)
    assert clock.sleeps == [7.0]  # larger than the 1s backoff


async def test_retry_after_is_capped():
    seq = iter([httpx.Response(503, headers={"retry-after": "99999"}), html_response()])
    f, clock = make(lambda r: next(seq))
    await f.fetch(URL)
    assert clock.sleeps == [120.0]


def test_parse_retry_after_forms():
    assert parse_retry_after("5") == 5.0
    assert parse_retry_after("garbage") is None and parse_retry_after(None) is None
    assert parse_retry_after("Wed, 21 Oct 2015 07:28:00 GMT") == 0.0  # past date


async def test_timeouts_and_network_errors_are_retried():
    def handler(req):
        raise httpx.ReadTimeout("slow", request=req)

    f, clock = make(handler, max_retries=2)
    with pytest.raises(FetchError) as err:
        await f.fetch(URL)
    assert err.value.attempts == 3 and err.value.permanent is False
    assert "timeout" in str(err.value)


async def test_robots_disallow_blocks_without_requesting_the_page():
    seen = []

    def handler(req):
        seen.append(req.url.path)
        if req.url.path == "/robots.txt":
            return httpx.Response(200, text="User-agent: *\nDisallow: /private/\n",
                                  headers={"content-type": "text/plain"})
        return html_response()

    f, _ = make(handler)
    await f.load_robots(URL)
    with pytest.raises(RobotsBlocked):
        await f.fetch(f"https://{HOST}/private/x")
    assert seen == ["/robots.txt"]
    await f.fetch(f"https://{HOST}/public/x")  # other paths still fine


async def test_robots_missing_allows_all_but_403_blocks_all_and_5xx_aborts():
    f, _ = make(lambda r: httpx.Response(404) if r.url.path == "/robots.txt" else html_response())
    await f.load_robots(URL)
    assert (await f.fetch(URL)).status_code == 200

    f, _ = make(lambda r: httpx.Response(403) if r.url.path == "/robots.txt" else html_response())
    await f.load_robots(URL)
    with pytest.raises(RobotsBlocked):
        await f.fetch(URL)

    f, _ = make(lambda r: httpx.Response(500), max_retries=1)
    with pytest.raises(RobotsUnavailable):
        await f.load_robots(URL)


async def test_robots_crawl_delay_slows_us_down():
    def handler(req):
        if req.url.path == "/robots.txt":
            return httpx.Response(200, text="User-agent: *\nCrawl-delay: 5\n",
                                  headers={"content-type": "text/plain"})
        return html_response()

    f, clock = make(handler, delay_seconds=1.0)
    await f.load_robots(URL)
    clock.sleeps.clear()
    await f.fetch(URL)
    await f.fetch(URL)
    assert 5.0 in clock.sleeps  # second request waited the robots delay, not our 1s


async def test_redirects_are_followed_by_hand_but_must_stay_on_host():
    def handler(req):
        if req.url.path == "/old":
            return httpx.Response(301, headers={"location": "/new"})
        if req.url.path == "/off":
            return httpx.Response(302, headers={"location": "https://evil.example.org/x"})
        if req.url.path == "/loop":
            return httpx.Response(302, headers={"location": "/loop"})
        return html_response()

    f, _ = make(handler)
    res = await f.fetch(f"https://{HOST}/old")
    assert res.final_url == f"https://{HOST}/new" and res.attempts == 2
    with pytest.raises(FetchError, match="not allowed"):
        await f.fetch(f"https://{HOST}/off")
    with pytest.raises(FetchError, match="too many redirects"):
        await f.fetch(f"https://{HOST}/loop")


async def test_host_not_on_allow_list_is_refused_before_any_request():
    calls = []
    f, _ = make(lambda r: (calls.append(1), html_response())[1])
    with pytest.raises(FetchError) as err:
        await f.fetch("https://other.example.org/a")
    assert err.value.attempts == 0 and calls == []


async def test_wrong_content_type_and_oversize_are_permanent_failures():
    f, _ = make(lambda r: httpx.Response(200, content=b"%PDF", headers={"content-type": "application/pdf"}))
    with pytest.raises(FetchError, match="content-type") as err:
        await f.fetch(URL)
    assert err.value.permanent

    big = httpx.Response(200, content=b"x" * 5000, headers={"content-type": "text/html"})
    f, _ = make(lambda r: big, max_bytes=1000)
    with pytest.raises(FetchError, match="larger") as err:
        await f.fetch(URL)
    assert err.value.permanent


async def test_sends_our_user_agent():
    seen = {}
    f, _ = make(lambda r: (seen.update(r.headers), html_response())[1])
    await f.fetch(URL)
    assert seen["user-agent"] == "TestBot/1.0"


async def test_rate_limiter_spaces_sequential_requests():
    clock = Clock()
    lim = RateLimiter(1.0, sleep=clock.sleep, monotonic=clock.mono)
    for _ in range(4):
        await lim.wait()
    assert clock.sleeps == [1.0, 1.0, 1.0]


async def test_rate_limiter_spaces_concurrent_workers():
    lim = RateLimiter(0.05, sleep=asyncio.sleep, monotonic=time.monotonic)
    starts: list[float] = []

    async def worker():
        await lim.wait()
        starts.append(time.monotonic())

    await asyncio.gather(*(worker() for _ in range(5)))
    starts.sort()
    gaps = [b - a for a, b in zip(starts, starts[1:])]
    assert all(g >= 0.04 for g in gaps), gaps
