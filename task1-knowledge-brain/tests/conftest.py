import os
import uuid
from pathlib import Path

import asyncpg
import pytest

from app.db import PostgresDatabase

os.environ.setdefault("MODEL_FAST", "test-fast-model")
os.environ.setdefault("MODEL_STRONG", "test-strong-model")
os.environ.setdefault("DATABASE_URL", "postgresql://u:p@localhost:5432/none")
os.environ.setdefault("BRAIN_API_KEY", "test-api-key")


@pytest.fixture
async def postgres_db():
    dsn = os.environ.get("TEST_DATABASE_URL")
    if not dsn:
        pytest.skip("TEST_DATABASE_URL not set")
    name = "brain_test_" + uuid.uuid4().hex[:10]
    admin = await asyncpg.connect(dsn)
    await admin.execute(f'CREATE DATABASE "{name}"')
    await admin.close()
    test_dsn = dsn.rpartition("/")[0] + "/" + name
    migrations = Path(__file__).resolve().parents[1] / "migrations"
    database = PostgresDatabase(test_dsn, migrations, embedding_dim=8)
    await database.connect(attempts=1)
    await database.migrate()
    try:
        yield database
    finally:
        await database.close()
        admin = await asyncpg.connect(dsn)
        await admin.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
        await admin.close()
