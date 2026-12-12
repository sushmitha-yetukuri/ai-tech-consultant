"""End to end: the real CLI against a local HTTP help center, including a hard kill mid-run."""
import asyncio
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import TASK1_ROOT
from fakesite import FakeSite


def cli_env(db, site: FakeSite, data_dir: Path, delay: str = "0.12") -> dict[str, str]:
    env = dict(os.environ)
    env.update(DATABASE_URL=db.dsn, SITEMAP_URL=f"{site.base}/sitemap.xml",
               CRAWL_DELAY_SECONDS=delay, CRAWL_CONCURRENCY="2", CRAWL_MAX_RETRIES="1",
               CRAWL_BACKOFF_BASE_SECONDS="0.01", INGESTION_DATA_DIR=str(data_dir),
               EMBEDDING_DIM="8")
    return env


def cli(args: list[str], env: dict[str, str], **kw) -> subprocess.CompletedProcess[str]:
    return subprocess.run([sys.executable, "-m", "ingestion.run", *args], cwd=TASK1_ROOT, env=env,
                          capture_output=True, text=True, timeout=120, **kw)


def summary(proc: subprocess.CompletedProcess[str]) -> dict:
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout)


async def test_limit_15_then_resume_finishes_without_refetching(db, tmp_path):
    with FakeSite(n_pages=20) as site:
        env = cli_env(db, site, tmp_path / "articles", delay="0.02")
        first = summary(cli(["--limit", "15"], env))
        assert first["crawl"]["saved"] == 15
        assert first["manifest"] == {"done": 15, "pending": 5}
        assert first["article_files"] == 15
        assert set(site.article_hits().values()) == {1}

        second = summary(cli(["--resume"], env))
        assert second["crawl"]["selected"] == 5 and second["manifest"] == {"done": 20}
        hits = site.article_hits()
        assert len(hits) == 20 and set(hits.values()) == {1}  # every article fetched exactly once
        assert site.hits["/sitemap.xml"] == 1                 # --resume did not re-read the sitemap

        third = summary(cli([], env))  # plain re-run: sitemap unchanged -> nothing to do
        assert third["sitemap"]["unchanged"] == 20 and third["crawl"]["selected"] == 0
        assert third["article_files"] == 20
        assert await db.pool.fetchval("SELECT count(*) FROM pages") == 20


async def test_kill_midway_then_resume_never_refetches_finished_pages(db, tmp_path):
    with FakeSite(n_pages=30) as site:
        env = cli_env(db, site, tmp_path / "articles", delay="0.15")
        proc = subprocess.Popen([sys.executable, "-m", "ingestion.run"], cwd=TASK1_ROOT, env=env,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            for _ in range(200):  # wait until a few pages are done, then kill -9
                done = await db.pool.fetchval("SELECT count(*) FROM pages WHERE status='done'")
                if done >= 6 or proc.poll() is not None:
                    break
                await asyncio.sleep(0.1)
            assert proc.poll() is None, "crawler finished before it could be killed"
            proc.kill()
            proc.wait(timeout=10)
        finally:
            if proc.poll() is None:
                proc.kill()

        done_before = {r["url"] for r in await db.pool.fetch(
            "SELECT url FROM pages WHERE status='done'")}
        assert 6 <= len(done_before) < 30
        paths_done = {"/articles/" + u.rsplit("/", 1)[-1] for u in done_before}
        hits_at_kill = site.article_hits()

        result = None
        for _ in range(20):  # the killed process's DB lock may need a moment to be released
            result = cli(["--resume"], env)
            if result.returncode != 2:
                break
            await asyncio.sleep(0.5)
        out = summary(result)
        assert out["manifest"] == {"done": 30}
        assert out["article_files"] == 30

        final = site.article_hits()
        assert len(final) == 30
        for path in paths_done:  # finished before the kill => never fetched again
            assert final[path] == hits_at_kill[path] == 1, path
        # at most the pages in flight at kill time (<= concurrency) were fetched twice
        refetched = [p for p, n in final.items() if n > 1]
        assert len(refetched) <= 2, refetched
        assert await db.pool.fetchval("SELECT count(*) FROM pages") == 30


async def test_sync_only_updates_the_manifest_without_fetching_pages(db, tmp_path):
    with FakeSite(n_pages=3) as site:
        env = cli_env(db, site, tmp_path / "articles", delay="0.01")
        out = summary(cli(["--sync-only"], env))
        assert out["sitemap"]["new"] == 3 and "crawl" not in out
        assert site.article_hits() == {}  # --sync-only fetched no pages


async def test_resume_with_empty_manifest_is_a_clear_error(db, tmp_path):
    with FakeSite(n_pages=2) as site:
        proc = cli(["--resume"], cli_env(db, site, tmp_path / "articles"))
        assert proc.returncode == 1 and "nothing to resume" in proc.stderr
