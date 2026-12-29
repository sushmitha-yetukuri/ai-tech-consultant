"""Postgres access and forward-only SQL migrations."""
from __future__ import annotations

import asyncio
import logging
from pathlib import Path
from typing import Protocol

import asyncpg

log = logging.getLogger("brain.db")

_MIGRATION_LOCK_ID = 727_001  # advisory lock so parallel starts do not race


class Database(Protocol):
    async def connect(self) -> None: ...
    async def close(self) -> None: ...
    async def ping(self) -> bool: ...
    async def migrate(self) -> list[str]: ...


def render_migration(sql: str, embedding_dim: int) -> str:
    return sql.replace("{{EMBEDDING_DIM}}", str(embedding_dim))


class PostgresDatabase:
    def __init__(self, dsn: str, migrations_dir: Path, embedding_dim: int) -> None:
        self._dsn = dsn
        self._migrations_dir = migrations_dir
        self._embedding_dim = embedding_dim
        self.pool: asyncpg.Pool | None = None

    async def connect(self, attempts: int = 15, delay: float = 2.0) -> None:
        last: Exception | None = None
        for attempt in range(1, attempts + 1):
            try:
                self.pool = await asyncpg.create_pool(self._dsn, min_size=1, max_size=10)
                return
            except (OSError, asyncpg.PostgresError) as exc:
                last = exc
                log.warning("database not ready (attempt %d/%d): %s", attempt, attempts, exc)
                await asyncio.sleep(delay)
        raise RuntimeError(f"could not connect to database: {last}")

    async def close(self) -> None:
        if self.pool is not None:
            await self.pool.close()
            self.pool = None

    async def ping(self) -> bool:
        if self.pool is None:
            return False
        try:
            async with self.pool.acquire(timeout=3) as conn:
                return await conn.fetchval("SELECT 1") == 1
        except Exception:  # health check must never raise
            return False

    async def migrate(self) -> list[str]:
        """Apply unapplied *.sql files in name order. Returns the names applied now."""
        if self.pool is None:
            raise RuntimeError("database is not connected")
        files = sorted(self._migrations_dir.glob("*.sql"))
        applied_now: list[str] = []
        async with self.pool.acquire() as conn:
            await conn.execute("SELECT pg_advisory_lock($1)", _MIGRATION_LOCK_ID)
            try:
                await conn.execute(
                    "CREATE TABLE IF NOT EXISTS schema_migrations ("
                    "name TEXT PRIMARY KEY, applied_at TIMESTAMPTZ NOT NULL DEFAULT now())"
                )
                done = {r["name"] for r in await conn.fetch("SELECT name FROM schema_migrations")}
                for path in files:
                    if path.name in done:
                        continue
                    sql = render_migration(path.read_text(encoding="utf-8"), self._embedding_dim)
                    async with conn.transaction():
                        await conn.execute(sql)
                        await conn.execute(
                            "INSERT INTO schema_migrations (name) VALUES ($1)", path.name
                        )
                    applied_now.append(path.name)
                    log.info("applied migration %s", path.name)
                dimension = await conn.fetchval("""SELECT atttypmod FROM pg_attribute
                    WHERE attrelid='chunks'::regclass AND attname='embedding'""")
                if dimension != self._embedding_dim:
                    raise RuntimeError(f"Database vector dimension {dimension} differs from configured {self._embedding_dim}; "
                                       "migrate and reindex before changing dimensions")
            finally:
                await conn.execute("SELECT pg_advisory_unlock($1)", _MIGRATION_LOCK_ID)
        return applied_now
