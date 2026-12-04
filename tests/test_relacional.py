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
