"""Conversation persistence in SQLite."""

from __future__ import annotations

from pathlib import Path

from db_relacional import RelationalDatabase


def _db(tmp_path: Path) -> RelationalDatabase:
    db = RelationalDatabase(tmp_path / "chatcdc.db")
    db.initialize()
    return db


def test_messages_are_persisted_in_order_with_roles_and_timestamps(tmp_path: Path) -> None:
    db = _db(tmp_path)
    session_id = db.create_session()

    db.add_message(session_id, "user", "Pergunta?")
    db.add_message(session_id, "assistant", "Resposta.", {"sufficient": True, "references": []})

    messages = db.get_messages(session_id)
    assert [m["role"] for m in messages] == ["user", "assistant"]
    assert messages[0]["content"] == "Pergunta?"
    assert messages[0]["details"] is None
    assert messages[1]["details"] == {"sufficient": True, "references": []}
    assert messages[0]["created_at"]


def test_unknown_session_does_not_exist(tmp_path: Path) -> None:
    db = _db(tmp_path)
    assert db.session_exists("inexistente") is False
    assert db.get_messages("inexistente") == []


def test_sessions_are_isolated(tmp_path: Path) -> None:
    db = _db(tmp_path)
    first, second = db.create_session(), db.create_session()
    db.add_message(first, "user", "só na primeira")

    assert db.get_messages(second) == []


def test_latest_ingestion_is_returned(tmp_path: Path) -> None:
    db = _db(tmp_path)
    assert db.latest_ingestion() is None

    db.record_ingestion("https://example.test", "aaa", 10)
    db.record_ingestion("https://example.test", "bbb", 12)

    latest = db.latest_ingestion()
    assert latest is not None
    assert latest["sha256"] == "bbb"
    assert latest["articles_found"] == 12


def _row(article_id: str, body: str) -> dict:
    return {
        "article_id": article_id,
        "doc_id": "cdc-art-" + article_id.split()[-1],
        "location": "TÍTULO I",
        "body": body,
        "status": "vigente",
        "status_notes": "",
        "source_url": "https://example.test",
        "text_sha256": "h-" + body,
    }


def test_catalogue_version_changes_only_when_text_changes(tmp_path: Path) -> None:
    db = _db(tmp_path)
    v1 = db.record_ingestion("https://example.test", "a", 2)
    db.sync_provisions([_row("Art. 1", "um"), _row("Art. 2", "dois")], v1)

    v2 = db.record_ingestion("https://example.test", "b", 2)
    changed = db.sync_provisions([_row("Art. 1", "um"), _row("Art. 2", "dois alterado")], v2)

    rows = db.get_provisions(["Art. 1", "Art. 2"])
    assert changed == 1
    assert rows["Art. 1"]["version"] == v1
    assert rows["Art. 2"]["version"] == v2
    assert rows["Art. 2"]["body"] == "dois alterado"


def test_catalogue_removes_provisions_missing_from_source(tmp_path: Path) -> None:
    db = _db(tmp_path)
    version = db.record_ingestion("https://example.test", "a", 2)
    db.sync_provisions([_row("Art. 1", "um"), _row("Art. 2", "dois")], version)

    db.sync_provisions([_row("Art. 1", "um")], version)

    assert db.count_provisions() == 1
    assert set(db.get_provisions(["Art. 1", "Art. 2"])) == {"Art. 1"}


def test_delete_session_removes_its_messages(tmp_path: Path) -> None:
    db = _db(tmp_path)
    session_id = db.create_session()
    db.add_exchange(session_id, "p", "r", {"sufficient": True})

    assert db.delete_session(session_id) is True
    assert db.get_messages(session_id) == []


def test_initialize_migrates_an_old_database_keeping_data(tmp_path: Path) -> None:
    import sqlite3

    path = tmp_path / "old.db"
    with sqlite3.connect(path) as conn:
        conn.execute("CREATE TABLE sessions (id TEXT PRIMARY KEY, created_at TEXT NOT NULL)")
        conn.execute("INSERT INTO sessions VALUES ('antiga', '2026-01-01T00:00:00+00:00')")
    db = RelationalDatabase(path)
    db.initialize()
    db.initialize()  # idempotent

    assert db.get_session("antiga")["updated_at"] == "2026-01-01T00:00:00+00:00"
