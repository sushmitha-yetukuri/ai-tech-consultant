"""Index normalized articles: python -m retrieval.run_index [--data-dir PATH]."""
from __future__ import annotations

import argparse
import asyncio
import os
from pathlib import Path

from app.config import MIGRATIONS_DIR
from app.db import PostgresDatabase
from app.provider_config import embedding_dimensions
from ingestion.config import DEFAULT_DATA_DIR
from retrieval.index import index_directory


async def _run(directory: Path) -> int:
    database_url = os.environ.get("DATABASE_URL", "")
    if not database_url:
        raise RuntimeError("DATABASE_URL is required")
    dimensions = embedding_dimensions()
    database = PostgresDatabase(database_url, MIGRATIONS_DIR, dimensions)
    await database.connect()
    try:
        await database.migrate()
        indexed, unchanged = await index_directory(database, directory)
        print(f"Indexed {indexed} article(s); unchanged {unchanged}.")
    finally:
        await database.close()
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Index normalized articles in Postgres.")
    parser.add_argument("--data-dir", type=Path, default=DEFAULT_DATA_DIR)
    args = parser.parse_args()
    return asyncio.run(_run(args.data_dir))


if __name__ == "__main__":
    raise SystemExit(main())
