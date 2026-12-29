"""Integration test: needs Postgres with pgvector. Set TEST_DATABASE_URL to run."""
import os
import uuid
from pathlib import Path

import asyncpg
import pytest

from app.db import PostgresDatabase

DSN = os.environ.get("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not DSN, reason="TEST_DATABASE_URL not set")
MIGRATIONS = Path(__file__).resolve().parent.parent / "migrations"
EXPECTED = {"pages", "chunks", "escalations", "expert_knowledge", "llm_calls", "schema_migrations"}


async def _fresh_db() -> tuple[str, str]:
    """Create a throwaway database so tests never touch real data."""
    assert DSN
    name = "t_" + uuid.uuid4().hex[:10]
    admin = await asyncpg.connect(DSN)
    await admin.execute(f'CREATE DATABASE "{name}"')
    await admin.close()
    base, _, _ = DSN.rpartition("/")
    return name, f"{base}/{name}"


async def _drop(name: str) -> None:
    admin = await asyncpg.connect(DSN)
    await admin.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
    await admin.close()


async def test_migrations_apply_cleanly_and_are_idempotent():
    name, dsn = await _fresh_db()
    db = PostgresDatabase(dsn, MIGRATIONS, embedding_dim=8)
    try:
        await db.connect(attempts=1)
        assert await db.migrate() == ["001_init.sql", "002_call_accounting.sql"]
        assert await db.migrate() == []  # second run applies nothing
        assert await db.ping()
        async with db.pool.acquire() as c:  # type: ignore[union-attr]
            tables = {r["tablename"] for r in await c.fetch(
                "SELECT tablename FROM pg_tables WHERE schemaname='public'")}
            assert EXPECTED <= tables

            # embedding dimension is templated
            await c.execute("INSERT INTO pages (url) VALUES ('https://x/a')")
            await c.execute(
                "INSERT INTO chunks (page_url, heading, text, embedding) "
                "VALUES ('https://x/a', 'Refunds', 'Issue a refund from billing', "
                "'[1,0,0,0,0,0,0,0]')")
            with pytest.raises(asyncpg.DataError):
                await c.execute("INSERT INTO chunks (page_url, text, embedding) "
                                "VALUES ('https://x/a', 't', '[1,2]')")

            # full-text column is generated
            hit = await c.fetchval(
                "SELECT count(*) FROM chunks WHERE tsv @@ plainto_tsquery('english','refund')")
            assert hit == 1

            # vector search works
            row = await c.fetchrow(
                "SELECT heading FROM chunks ORDER BY embedding <=> '[1,0,0,0,0,0,0,0]' LIMIT 1")
            assert row["heading"] == "Refunds"

            # constraints
            with pytest.raises(asyncpg.CheckViolationError):
                await c.execute("UPDATE pages SET status='bogus' WHERE url='https://x/a'")
            with pytest.raises(asyncpg.CheckViolationError):
                await c.execute("INSERT INTO chunks (page_url, text, kind) "
                                "VALUES ('https://x/a','t','image')")  # image needs image_url

            # escalation -> expert knowledge flow
            eid = await c.fetchval(
                "INSERT INTO escalations (question) VALUES ('q?') RETURNING id")
            await c.execute("INSERT INTO expert_knowledge (escalation_id, answer) "
                            "VALUES ($1,'a')", eid)
            with pytest.raises(asyncpg.UniqueViolationError):
                await c.execute("INSERT INTO expert_knowledge (escalation_id, answer) "
                                "VALUES ($1,'dup')", eid)

            # deleting a page removes its chunks
            await c.execute("DELETE FROM pages WHERE url='https://x/a'")
            assert await c.fetchval("SELECT count(*) FROM chunks") == 0

            await c.execute("INSERT INTO llm_calls (task, model) VALUES ('t','m')")
    finally:
        await db.close()
        await _drop(name)
