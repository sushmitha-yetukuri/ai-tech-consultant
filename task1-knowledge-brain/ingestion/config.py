"""Ingestion settings, read from the same env vars as the rest of the Brain.

Kept separate from app.config on purpose: crawling must not need model names or API keys.
"""
from __future__ import annotations

from pathlib import Path
from urllib.parse import urlsplit

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

TASK1_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DATA_DIR = TASK1_ROOT / "data" / "articles"


class IngestionSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(".env", "../.env"), extra="ignore", populate_by_name=True
    )

    database_url: str = Field(alias="DATABASE_URL")
    sitemap_url: str = Field(
        default="https://support.brilliantdirectories.com/support/sitemap.xml",
        alias="SITEMAP_URL",
    )
    concurrency: int = Field(default=2, alias="CRAWL_CONCURRENCY", ge=1, le=10)
    delay_seconds: float = Field(default=1.0, alias="CRAWL_DELAY_SECONDS", ge=0)
    timeout_seconds: float = Field(default=20.0, alias="CRAWL_TIMEOUT_SECONDS", gt=0)
    max_retries: int = Field(default=4, alias="CRAWL_MAX_RETRIES", ge=0, le=10)
    backoff_base_seconds: float = Field(default=1.0, alias="CRAWL_BACKOFF_BASE_SECONDS", ge=0)
    backoff_cap_seconds: float = Field(default=60.0, alias="CRAWL_BACKOFF_CAP_SECONDS", ge=0)
    max_page_bytes: int = Field(default=5_000_000, alias="CRAWL_MAX_PAGE_BYTES", gt=0)
    user_agent: str = Field(
        default="CapstoneKnowledgeBrain/0.1 (student project; polite crawler)",
        alias="CRAWL_USER_AGENT",
    )
    allowed_hosts_csv: str = Field(default="", alias="CRAWL_ALLOWED_HOSTS")
    data_dir: Path = Field(default=DEFAULT_DATA_DIR, alias="INGESTION_DATA_DIR")
    embedding_dim: int = Field(default=1024, alias="EMBEDDING_DIM")

    def allowed_hosts(self) -> set[str]:
        """Only the sitemap's own host by default. Extra hosts must be listed explicitly."""
        hosts = {(urlsplit(self.sitemap_url).hostname or "").lower()}
        hosts |= {h.strip().lower() for h in self.allowed_hosts_csv.split(",") if h.strip()}
        hosts.discard("")
        return hosts
