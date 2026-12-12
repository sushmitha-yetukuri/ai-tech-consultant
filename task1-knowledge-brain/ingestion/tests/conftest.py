"""Shared fixtures. DB tests need TEST_DATABASE_URL (a Postgres with pgvector); they skip otherwise."""
from __future__ import annotations

import os
import sys
import uuid
from dataclasses import dataclass
from pathlib import Path

import asyncpg
import pytest

TASK1_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(TASK1_ROOT))  # so `import ingestion` / `import app` work under bare `pytest`

from app.db import PostgresDatabase  # noqa: E402

DSN = os.environ.get("TEST_DATABASE_URL")
FIXTURES = Path(__file__).parent / "fixtures"
MIGRATIONS = TASK1_ROOT / "migrations"


def fixture_html(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


@dataclass
class Db:
    dsn: str
    pool: asyncpg.Pool


@pytest.fixture
async def db():
    if not DSN:
        pytest.skip("TEST_DATABASE_URL not set")
    name = "t_" + uuid.uuid4().hex[:10]
    admin = await asyncpg.connect(DSN)
    await admin.execute(f'CREATE DATABASE "{name}"')
    await admin.close()
    dsn = DSN.rpartition("/")[0] + "/" + name
    database = PostgresDatabase(dsn, MIGRATIONS, embedding_dim=8)
    await database.connect(attempts=1)
    await database.migrate()
    try:
        yield Db(dsn=dsn, pool=database.pool)  # type: ignore[arg-type]
    finally:
        await database.close()
        admin = await asyncpg.connect(DSN)
        await admin.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
        await admin.close()


class Clock:
    """Fake clock + sleep so retry/backoff tests run instantly and can assert exact delays."""

    def __init__(self) -> None:
        self.t = 0.0
        self.sleeps: list[float] = []

    def mono(self) -> float:
        return self.t

    async def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.t += seconds
