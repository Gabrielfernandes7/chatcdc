"""API endpoints, validation and the conversation flow, with a fake model client."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

import rag
from app import create_app
from conftest import SAMPLE_HTML, FakeModels


@pytest.fixture
def client(settings_in, monkeypatch):
    monkeypatch.setattr(rag, "MIN_EXPECTED_ARTICLES", 3)
    app = create_app(
        settings=settings_in,
        models=FakeModels(),
        fetch=lambda url: SAMPLE_HTML.encode("utf-8"),
    )
    with TestClient(app) as test_client:
        yield test_client


def test_home_page_is_rendered_from_pug(client) -> None:
    response = client.get("/")

    assert response.status_code == 200
    assert "<title>ChatCDC</title>" in response.text
    assert 'id="chat-form"' in response.text
    assert "{{" not in response.text and "{%" not in response.text


def test_static_assets_are_served(client) -> None:
    css = client.get("/static/css/app.css")
    js = client.get("/static/js/chat.js")

    assert css.status_code == 200 and "chatcdc" in css.text
    assert js.status_code == 200 and "fetch(" in js.text


def test_health_reports_status_and_index_size(client) -> None:
    body = client.get("/health").json()

    assert body == {"status": "ok", "ollama_reachable": True, "indexed_articles": 0}


def test_chat_before_ingestion_is_a_conflict(client) -> None:
    response = client.post("/chat", json={"question": "Qual o prazo para reclamar?"})
    assert response.status_code == 409


def test_ingestion_requires_the_admin_token(client) -> None:
    assert client.post("/admin/ingest/cdc").status_code == 401
    assert client.post("/admin/ingest/cdc", headers={"X-Admin-Token": "errado"}).status_code == 401


def test_ingestion_indexes_then_skips_unchanged_source(client) -> None:
    headers = {"X-Admin-Token": "secret-token"}

    first = client.post("/admin/ingest/cdc", headers=headers).json()
    second = client.post("/admin/ingest/cdc", headers=headers).json()

    assert first["articles_found"] == 5
    assert first["articles_embedded"] == 5
    assert first["skipped"] is False
    assert second["skipped"] is True
    assert client.get("/health").json()["indexed_articles"] == 5


def test_chat_returns_answer_with_literal_references_and_stores_history(client) -> None:
    client.post("/admin/ingest/cdc", headers={"X-Admin-Token": "secret-token"})

    response = client.post("/chat", json={"question": "Qual o prazo para reclamar de vício aparente?"})
    body = response.json()

    assert response.status_code == 200
    assert body["details"]["sufficient"] is True
    assert body["details"]["references"]
    reference = body["details"]["references"][0]
    assert reference["text"].startswith("Art.")
    assert reference["source_url"] == "https://example.test/l8078.htm"
    assert body["details"]["unverified_citations"] == []

    history = client.get(f"/history/{body['session_id']}").json()
    assert [m["role"] for m in history["messages"]] == ["user", "assistant"]
    assert history["messages"][1]["details"]["sufficient"] is True


def test_follow_up_uses_the_same_session(client) -> None:
    client.post("/admin/ingest/cdc", headers={"X-Admin-Token": "secret-token"})
    first = client.post("/chat", json={"question": "Qual o prazo para reclamar?"}).json()

    second = client.post(
        "/chat", json={"session_id": first["session_id"], "question": "E para produto durável?"}
    ).json()

    assert second["session_id"] == first["session_id"]
    assert len(client.get(f"/history/{first['session_id']}").json()["messages"]) == 4


def test_unknown_session_is_not_found(client) -> None:
    assert client.get("/history/naoexiste").status_code == 404
    assert client.post("/chat", json={"session_id": "naoexiste", "question": "Pergunta válida"}).status_code == 404


def test_question_length_is_validated(client) -> None:
    assert client.post("/chat", json={"question": "a"}).status_code == 422


def test_sessions_list_shows_past_conversations_most_recent_first(client) -> None:
    client.post("/admin/ingest/cdc", headers={"X-Admin-Token": "secret-token"})
    first = client.post("/chat", json={"question": "Primeira pergunta sobre prazos?"}).json()
    second = client.post("/chat", json={"question": "Segunda pergunta sobre cobrança?"}).json()

    sessions = client.get("/sessions").json()["sessions"]

    assert [s["session_id"] for s in sessions] == [second["session_id"], first["session_id"]]
    assert sessions[0]["title"] == "Segunda pergunta sobre cobrança?"
    assert sessions[0]["message_count"] == 2


def test_session_crud(client) -> None:
    created = client.post("/sessions", json={"title": "  Minha   conversa "})
    session_id = created.json()["session_id"]
    assert created.status_code == 201
    assert created.json()["title"] == "Minha conversa"

    renamed = client.patch(f"/sessions/{session_id}", json={"title": "Prazos"})
    assert renamed.json()["title"] == "Prazos"
    assert client.get("/sessions").json()["sessions"][0]["title"] == "Prazos"

    assert client.delete(f"/sessions/{session_id}").status_code == 204
    assert client.get("/sessions").json()["sessions"] == []
    assert client.get(f"/history/{session_id}").status_code == 404


def test_session_crud_rejects_blank_title_and_unknown_id(client) -> None:
    session_id = client.post("/sessions").json()["session_id"]

    assert client.patch(f"/sessions/{session_id}", json={"title": "   "}).status_code == 422
    assert client.patch("/sessions/naoexiste", json={"title": "x"}).status_code == 404
    assert client.delete("/sessions/naoexiste").status_code == 404


def test_page_sends_security_headers(client) -> None:
    assert "default-src 'self'" in client.get("/").headers["content-security-policy"]


def test_chat_stream_emits_progress_then_stores_the_answer(client) -> None:
    import json

    client.post("/admin/ingest/cdc", headers={"X-Admin-Token": "secret-token"})
    response = client.post("/chat/stream", json={"question": "Qual o prazo para reclamar?"})
    events = [json.loads(line) for line in response.text.splitlines()]

    assert {"status", "token"} <= {event["type"] for event in events}
    done = events[-1]
    assert done["type"] == "done"
    streamed = "".join(e["text"] for e in events if e["type"] == "token")
    assert streamed.strip() == done["answer"]
    assert len(client.get(f"/history/{done['session_id']}").json()["messages"]) == 2


def test_chat_stream_reports_errors_as_events(client) -> None:
    response = client.post("/chat/stream", json={"question": "Qual o prazo?"})

    assert '"type": "error"' in response.text
    assert client.get("/sessions").json()["sessions"] == []
