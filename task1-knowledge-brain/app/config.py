"""Settings come from environment variables only. Model names have no defaults on purpose."""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict
from pydantic import AliasChoices

MIGRATIONS_DIR = Path(__file__).resolve().parent.parent / "migrations"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # Models: must be provided by the environment.
    model_fast: str = Field(default="", alias="MODEL_FAST")
    model_strong: str = Field(default="", alias="MODEL_STRONG")
    anthropic_api_key: str | None = Field(default=None, alias="ANTHROPIC_API_KEY")

    database_url: str = Field(alias="DATABASE_URL")
    auto_migrate: bool = Field(default=True, alias="AUTO_MIGRATE")
    embedding_dim: int = Field(default=1024, validation_alias=AliasChoices("EMBEDDING_DIMENSIONS", "EMBEDDING_DIM"), ge=8, le=2000)

    brain_api_key: str | None = Field(default=None, alias="BRAIN_API_KEY")

    sitemap_url: str = Field(
        default="https://support.brilliantdirectories.com/support/sitemap.xml",
        alias="SITEMAP_URL",
    )
    crawl_concurrency: int = Field(default=2, alias="CRAWL_CONCURRENCY", ge=1, le=10)
    crawl_delay_seconds: float = Field(default=1.0, alias="CRAWL_DELAY_SECONDS", ge=0)
    crawl_timeout_seconds: float = Field(default=20.0, alias="CRAWL_TIMEOUT_SECONDS", gt=0)
    crawl_max_retries: int = Field(default=4, alias="CRAWL_MAX_RETRIES", ge=0, le=10)
    llm_timeout_seconds: float = Field(default=60.0, alias="LLM_TIMEOUT_SECONDS", gt=0)

    migrations_dir: Path = MIGRATIONS_DIR


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]
