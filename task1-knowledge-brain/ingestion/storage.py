"""Normalized article JSON on disk: one file per URL, written atomically, safe to overwrite."""
from __future__ import annotations

import os
import tempfile
from pathlib import Path

from ingestion.models import Article, article_id_for


class ArticleStorage:
    def __init__(self, directory: Path) -> None:
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True)

    def path_for(self, url: str) -> Path:
        return self.directory / f"{article_id_for(url)}.json"

    def write(self, article: Article) -> Path:
        path = self.path_for(article.url)
        data = article.model_dump_json(indent=2)
        fd, tmp = tempfile.mkstemp(dir=self.directory, prefix=".tmp-", suffix=".json")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(data)
            os.replace(tmp, path)  # atomic: a crash never leaves half a file
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise
        return path

    def read(self, url: str) -> Article | None:
        path = self.path_for(url)
        if not path.exists():
            return None
        return Article.model_validate_json(path.read_text(encoding="utf-8"))

    def delete(self, url: str) -> bool:
        path = self.path_for(url)
        if path.exists():
            path.unlink()
            return True
        return False

    def count(self) -> int:
        return sum(1 for _ in self.directory.glob("*.json"))
