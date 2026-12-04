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
    created_at TEXT NOT NULL,
    title TEXT,
    updated_at TEXT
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

-- Cache de respostas: a chave inclui a versão do corpus, os modelos e os parâmetros.
CREATE TABLE IF NOT EXISTS answer_cache (
    key TEXT PRIMARY KEY,
    payload TEXT NOT NULL,
    created_at TEXT NOT NULL
);

-- Catálogo canônico de dispositivos: fonte da verdade para texto, status e citação.
-- "version" é o id da ingestão que alterou pela última vez o texto do dispositivo.
CREATE TABLE IF NOT EXISTS provisions (
    article_id TEXT PRIMARY KEY,
    doc_id TEXT NOT NULL,
    location TEXT NOT NULL,
    body TEXT NOT NULL,
    status TEXT NOT NULL,
    status_notes TEXT NOT NULL,
    source_url TEXT NOT NULL,
    text_sha256 TEXT NOT NULL,
    version INTEGER NOT NULL,
    updated_at TEXT NOT NULL
);
"""


def utc_now() -> str:
    """Return the current UTC time as an ISO 8601 string."""
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def activity_stamp() -> str:
    """Timestamp with microseconds, used to order sessions by last activity."""
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


class RelationalDatabase:
    """Small SQLite wrapper; each operation opens and closes its own connection."""

    def __init__(self, path: Path) -> None:
        self._path = path

    def initialize(self) -> None:
        """Create the database file and tables if they do not exist."""
        self._path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as conn:
            conn.executescript(SCHEMA)
            self._migrate(conn)

    @staticmethod
    def _migrate(conn: sqlite3.Connection) -> None:
        """Add columns introduced after the first release; existing rows are preserved."""
        columns = {row["name"] for row in conn.execute("PRAGMA table_info(sessions)")}
        for column in ("title", "updated_at"):
            if column not in columns:
                conn.execute(f"ALTER TABLE sessions ADD COLUMN {column} TEXT")
        conn.execute(
            "UPDATE sessions SET updated_at = COALESCE("
            "(SELECT MAX(created_at) FROM messages WHERE session_id = sessions.id), created_at)"
            " WHERE updated_at IS NULL"
        )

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

    def create_session(self, title: str | None = None) -> str:
        """Create a new chat session and return its identifier."""
        session_id = uuid.uuid4().hex
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO sessions (id, created_at, title, updated_at) VALUES (?, ?, ?, ?)",
                (session_id, utc_now(), title, activity_stamp()),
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
        with self._connect() as conn:
            self._insert_message(conn, session_id, role, content, details)

    def add_exchange(
        self, session_id: str, question: str, answer: str, details: dict[str, Any]
    ) -> None:
        """Store a question and its answer in a single transaction."""
        with self._connect() as conn:
            self._insert_message(conn, session_id, "user", question, None)
            self._insert_message(conn, session_id, "assistant", answer, details)

    @staticmethod
    def _insert_message(
        conn: sqlite3.Connection,
        session_id: str,
        role: str,
        content: str,
        details: dict[str, Any] | None,
    ) -> None:
        details_json = json.dumps(details, ensure_ascii=False) if details else None
        conn.execute(
            "INSERT INTO messages (session_id, role, content, details_json, created_at)"
            " VALUES (?, ?, ?, ?, ?)",
            (session_id, role, content, details_json, utc_now()),
        )
        conn.execute("UPDATE sessions SET updated_at = ? WHERE id = ?", (activity_stamp(), session_id))

    def list_sessions(self, limit: int = 100) -> list[dict[str, Any]]:
        """Return sessions ordered by last activity, most recent first."""
        with self._connect() as conn:
            rows = conn.execute(
                self._SUMMARY_SQL + " ORDER BY s.updated_at DESC, s.rowid DESC LIMIT ?", (limit,)
            ).fetchall()
        return [self._summary(row) for row in rows]

    def get_session(self, session_id: str) -> dict[str, Any] | None:
        """Return one session summary, or None if it does not exist."""
        with self._connect() as conn:
            row = conn.execute(self._SUMMARY_SQL + " WHERE s.id = ?", (session_id,)).fetchone()
        return self._summary(row) if row else None

    def rename_session(self, session_id: str, title: str) -> bool:
        """Set a session title. Return False if the session does not exist."""
        with self._connect() as conn:
            cursor = conn.execute("UPDATE sessions SET title = ? WHERE id = ?", (title, session_id))
        return cursor.rowcount > 0

    def delete_session(self, session_id: str) -> bool:
        """Delete a session and its messages. Return False if it does not exist."""
        with self._connect() as conn:
            cursor = conn.execute("DELETE FROM sessions WHERE id = ?", (session_id,))
        return cursor.rowcount > 0

    _SUMMARY_SQL = (
        "SELECT s.id, s.created_at, s.updated_at, s.title,"
        " (SELECT content FROM messages m WHERE m.session_id = s.id AND m.role = 'user'"
        "  ORDER BY m.id LIMIT 1) AS first_question,"
        " (SELECT COUNT(*) FROM messages m WHERE m.session_id = s.id) AS message_count"
        " FROM sessions s"
    )

    @staticmethod
    def _summary(row: sqlite3.Row) -> dict[str, Any]:
        # Without an explicit title, the first question names the conversation.
        return {
            "session_id": row["id"],
            "title": row["title"] or (row["first_question"] or "Nova conversa")[:80],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "message_count": row["message_count"],
        }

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

    def record_ingestion(self, source_url: str, sha256: str, articles_found: int) -> int:
        """Record a successful CDC ingestion and return its id (the catalogue version)."""
        with self._connect() as conn:
            cursor = conn.execute(
                "INSERT INTO ingestions (source_url, sha256, articles_found, ingested_at)"
                " VALUES (?, ?, ?, ?)",
                (source_url, sha256, articles_found, utc_now()),
            )
            return int(cursor.lastrowid)

    def sync_provisions(self, rows: list[dict[str, Any]], version: int, prefix: str = "") -> int:
        """Insert or update catalogue rows and delete those no longer in the source.

        A row's version changes only when its text hash changes. Returns the number of rows
        whose text changed or was added.
        """
        changed = 0
        now = utc_now()
        with self._connect() as conn:
            existing = {
                row["article_id"]: row["text_sha256"]
                for row in conn.execute("SELECT article_id, text_sha256 FROM provisions")
            }
            for row in rows:
                if existing.get(row["article_id"]) == row["text_sha256"]:
                    conn.execute(
                        "UPDATE provisions SET location = ?, status = ?, status_notes = ?,"
                        " source_url = ? WHERE article_id = ?",
                        (row["location"], row["status"], row["status_notes"], row["source_url"], row["article_id"]),
                    )
                    continue
                changed += 1
                conn.execute(
                    "INSERT INTO provisions (article_id, doc_id, location, body, status, status_notes,"
                    " source_url, text_sha256, version, updated_at)"
                    " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"
                    " ON CONFLICT(article_id) DO UPDATE SET doc_id = excluded.doc_id,"
                    " location = excluded.location, body = excluded.body, status = excluded.status,"
                    " status_notes = excluded.status_notes, source_url = excluded.source_url,"
                    " text_sha256 = excluded.text_sha256, version = excluded.version,"
                    " updated_at = excluded.updated_at",
                    (row["article_id"], row["doc_id"], row["location"], row["body"], row["status"],
                     row["status_notes"], row["source_url"], row["text_sha256"], version, now),
                )
            # Only rows of the same source (doc_id prefix) can be removed.
            keep = [row["article_id"] for row in rows]
            placeholders = ",".join("?" * len(keep))
            conn.execute(
                f"DELETE FROM provisions WHERE doc_id LIKE ? AND article_id NOT IN ({placeholders})",
                (prefix + "%", *keep),
            )
        return changed

    def get_provisions(self, article_ids: list[str]) -> dict[str, dict[str, Any]]:
        """Return catalogue rows for the given article ids, keyed by article_id."""
        if not article_ids:
            return {}
        placeholders = ",".join("?" * len(article_ids))
        with self._connect() as conn:
            rows = conn.execute(
                f"SELECT * FROM provisions WHERE article_id IN ({placeholders})", article_ids
            ).fetchall()
        return {row["article_id"]: dict(row) for row in rows}

    def get_cached_answer(self, key: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute("SELECT payload FROM answer_cache WHERE key = ?", (key,)).fetchone()
        return json.loads(row["payload"]) if row else None

    def put_cached_answer(self, key: str, payload: dict[str, Any], max_entries: int = 500) -> None:
        """Store an answer, keeping only the most recent ``max_entries``."""
        with self._connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO answer_cache (key, payload, created_at) VALUES (?, ?, ?)",
                (key, json.dumps(payload, ensure_ascii=False), utc_now()),
            )
            conn.execute(
                "DELETE FROM answer_cache WHERE rowid NOT IN"
                " (SELECT rowid FROM answer_cache ORDER BY rowid DESC LIMIT ?)",
                (max_entries,),
            )

    def clear_answer_cache(self) -> None:
        with self._connect() as conn:
            conn.execute("DELETE FROM answer_cache")

    def count_provisions(self, prefix: str = "") -> int:
        with self._connect() as conn:
            return int(conn.execute(
                "SELECT COUNT(*) FROM provisions WHERE doc_id LIKE ?", (prefix + "%",)
            ).fetchone()[0])

    def latest_ingestion(self, source_url: str | None = None) -> dict[str, Any] | None:
        """Most recent ingestion record, optionally for one source; None if there is none."""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT id, source_url, sha256, articles_found, ingested_at FROM ingestions"
                " WHERE ? IS NULL OR source_url = ? ORDER BY id DESC LIMIT 1",
                (source_url, source_url),
            ).fetchone()
        return dict(row) if row else None
