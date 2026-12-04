"""End-to-end checks with real Ollama models and the real CDC index.

Run with:  CHATCDC_INTEGRATION=1 .venv/bin/python -m pytest -m integration
Requires Ollama running with embeddinggemma-2:270m and gemma3:4b, and an ingested CDC.
"""

from __future__ import annotations

import os

import pytest

from db_relacional import RelationalDatabase
from db_vetorial import VectorDatabase
from rag import CDCAssistant, OllamaModels, Settings, EMBEDDING_MODEL

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(os.getenv("CHATCDC_INTEGRATION") != "1", reason="set CHATCDC_INTEGRATION=1 to run"),
]


@pytest.fixture(scope="module")
def assistant() -> CDCAssistant:
    settings = Settings.from_env()
    db = RelationalDatabase(settings.sqlite_path)
    db.initialize()
    assistant = CDCAssistant(settings, db, VectorDatabase(settings.chroma_path), OllamaModels(settings.ollama_timeout))
    if assistant.indexed_articles == 0:
        pytest.skip("CDC not indexed; run the ingestion endpoint first")
    return assistant


def test_embedding_dimension_is_768_for_installed_model() -> None:
    vector = OllamaModels(timeout=60).embed_query("teste de dimensão")
    assert len(vector) == 768, f"{EMBEDDING_MODEL} returned {len(vector)} dimensions"


def test_answer_references_match_indexed_text(assistant: CDCAssistant) -> None:
    result = assistant.answer("Posso desistir de uma compra feita pela internet em até sete dias?")

    assert result.sufficient is True
    for reference in result.references:
        assert reference.body.startswith(reference.article_id)
        assert reference.source_url == assistant._settings.source_url


def test_out_of_scope_question_is_refused_without_generation(assistant: CDCAssistant) -> None:
    settings = assistant._settings
    strict = CDCAssistant(settings=Settings(**{**settings.__dict__, "max_distance": 0.0}),
                          db=assistant._db, vectors=assistant._vectors, models=assistant._models)
    result = strict.answer("Qual é a alíquota do ICMS sobre energia elétrica?")

    assert result.sufficient is False
    assert result.references == []
