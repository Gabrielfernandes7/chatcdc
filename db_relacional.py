"""SQLite persistence: chat sessions, messages and CDC ingestion records."""

from __future__ import annotations

import json
import sqlite3
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions (
    id TEXT PRIMARY KEY,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    role TEXT NOT NULL CHECK (role IN ('user', 'assistant')),
    content TEXT NOT NULL,
    details_json TEXT,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_messages_session ON messages(session_id, id);

CREATE TABLE IF NOT EXISTS ingestions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source_url TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    articles_found INTEGER NOT NULL,
    ingested_at TEXT NOT NULL
);
"""


def utc_now() -> str:
    """Return the current UTC time as an ISO 8601 string."""
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class RelationalDatabase:
    """Small SQLite wrapper; each operation opens and closes its own connection."""

    def __init__(self, path: Path) -> None:
        self._path = path

    def initialize(self) -> None:
        """Create the database file and tables if they do not exist."""
        self._path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as conn:
            conn.executescript(SCHEMA)

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self._path)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        try:
            with conn:  # commits on success, rolls back on error
                yield conn
        finally:
            conn.close()

    def create_session(self) -> str:
        """Create a new chat session and return its identifier."""
        session_id = uuid.uuid4().hex
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO sessions (id, created_at) VALUES (?, ?)",
                (session_id, utc_now()),
            )
        return session_id

    def session_exists(self, session_id: str) -> bool:
        """Return True when a session with this identifier exists."""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT 1 FROM sessions WHERE id = ?", (session_id,)
            ).fetchone()
        return row is not None

    def add_message(
        self,
        session_id: str,
        role: str,
        content: str,
        details: dict[str, Any] | None = None,
    ) -> None:
        """Append a message to a session. ``details`` holds answer metadata as JSON."""
        details_json = json.dumps(details, ensure_ascii=False) if details else None
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO messages (session_id, role, content, details_json, created_at)"
                " VALUES (?, ?, ?, ?, ?)",
                (session_id, role, content, details_json, utc_now()),
            )

    def get_messages(self, session_id: str) -> list[dict[str, Any]]:
        """Return the messages of a session in chronological order."""
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT role, content, details_json, created_at FROM messages"
                " WHERE session_id = ? ORDER BY id",
                (session_id,),
            ).fetchall()
        return [
            {
                "role": row["role"],
                "content": row["content"],
                "created_at": row["created_at"],
                "details": json.loads(row["details_json"]) if row["details_json"] else None,
            }
            for row in rows
        ]

    def record_ingestion(self, source_url: str, sha256: str, articles_found: int) -> str:
        """Record a successful CDC ingestion and return its timestamp."""
        ingested_at = utc_now()
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO ingestions (source_url, sha256, articles_found, ingested_at)"
                " VALUES (?, ?, ?, ?)",
                (source_url, sha256, articles_found, ingested_at),
            )
        return ingested_at

    def latest_ingestion(self) -> dict[str, Any] | None:
        """Return the most recent ingestion record, or None if the CDC was never ingested."""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT source_url, sha256, articles_found, ingested_at FROM ingestions"
                " ORDER BY id DESC LIMIT 1"
            ).fetchone()
        return dict(row) if row else None
