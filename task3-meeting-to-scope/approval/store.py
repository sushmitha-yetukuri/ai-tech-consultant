"""SQLite project versions; the baseline is always the newest approved version."""
from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4


class ApprovalError(ValueError):
    """Raised when a project version cannot be approved or sent."""


class ProjectStore:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as db:
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("""CREATE TABLE IF NOT EXISTS versions (
                id TEXT PRIMARY KEY, project_id TEXT NOT NULL, version INTEGER NOT NULL,
                state TEXT NOT NULL CHECK(state IN ('draft','approved')),
                reviewer TEXT, created_at TEXT NOT NULL, approved_at TEXT,
                payload TEXT NOT NULL, UNIQUE(project_id, version))""")

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, timeout=10)
        conn.row_factory = sqlite3.Row
        return conn

    def create_draft(self, project_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        with self._connect() as db:
            number = int(db.execute("SELECT COALESCE(MAX(version),0)+1 FROM versions WHERE project_id=?", (project_id,)).fetchone()[0])
            item = {"id": str(uuid4()), "project_id": project_id, "version": number,
                    "state": "draft", "reviewer": None,
                    "created_at": datetime.now(UTC).isoformat(), "approved_at": None,
                    "payload": payload}
            db.execute("INSERT INTO versions VALUES (?,?,?,?,?,?,?,?)", (
                item["id"], project_id, number, "draft", None, item["created_at"], None,
                json.dumps(payload, ensure_ascii=False)))
            return item

    def get_version(self, version_id: str) -> dict[str, Any] | None:
        with self._connect() as db:
            row = db.execute("SELECT * FROM versions WHERE id=?", (version_id,)).fetchone()
        return self._decode(row) if row else None

    def list_versions(self, project_id: str) -> list[dict[str, Any]]:
        with self._connect() as db:
            rows = db.execute("SELECT * FROM versions WHERE project_id=? ORDER BY version", (project_id,)).fetchall()
        return [self._decode(row) for row in rows]

    def approved_baseline(self, project_id: str) -> dict[str, Any] | None:
        with self._connect() as db:
            row = db.execute("SELECT * FROM versions WHERE project_id=? AND state='approved' ORDER BY version DESC LIMIT 1", (project_id,)).fetchone()
        return self._decode(row) if row else None

    def approve(self, version_id: str, reviewer: str) -> dict[str, Any]:
        name = reviewer.strip()
        if not name:
            raise ApprovalError("A named reviewer is required")
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM versions WHERE id=?", (version_id,)).fetchone()
            if row is None:
                raise KeyError(version_id)
            approved_at = datetime.now(UTC).isoformat()
            db.execute("UPDATE versions SET state='approved', reviewer=?, approved_at=? WHERE id=?", (name, approved_at, version_id))
            result = db.execute("SELECT * FROM versions WHERE id=?", (version_id,)).fetchone()
            return self._decode(result)

    def get_sendable(self, version_id: str) -> dict[str, Any]:
        item = self.get_version(version_id)
        if item is None:
            raise KeyError(version_id)
        if item["state"] != "approved" or not item["reviewer"]:
            raise ApprovalError("Cannot send an unapproved scope version")
        return item

    @staticmethod
    def _decode(row: sqlite3.Row) -> dict[str, Any]:
        item = dict(row)
        item["payload"] = json.loads(item["payload"])
        return item
