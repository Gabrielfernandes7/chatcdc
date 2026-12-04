"""Answer policy: refusals when retrieval or the model finds no relevant provision."""

from __future__ import annotations

import pytest

import rag
from conftest import SAMPLE_HTML, FakeModels
from db_relacional import RelationalDatabase
from db_vetorial import VectorDatabase
from rag import RELEVANCE_SYSTEM_PROMPT, CDCAssistant, Settings


@pytest.fixture(autouse=True)
def _small_fixture_allowed(monkeypatch: pytest.MonkeyPatch) -> None:
    # The sample page has 5 articles; the real page has 130.
    monkeypatch.setattr(rag, "MIN_EXPECTED_ARTICLES", 3)


class IrrelevantModels(FakeModels):
    """The relevance gate answers NAO; any other call would be a bug."""

    def generate(self, messages, temperature=0.1):
        if messages[0]["content"] == RELEVANCE_SYSTEM_PROMPT:
            return "NAO"
        raise AssertionError("não deveria gerar resposta quando o contexto é irrelevante")


def _assistant(settings_in: Settings, models: FakeModels) -> CDCAssistant:
    db = RelationalDatabase(settings_in.sqlite_path)
    db.initialize()
    vectors = VectorDatabase(settings_in.chroma_path)
    assistant = CDCAssistant(settings_in, db, vectors, models, fetch=lambda url: SAMPLE_HTML.encode())
    assistant.ingest()
    return assistant


def test_irrelevant_context_is_refused_without_answer_generation(settings_in: Settings) -> None:
    assistant = _assistant(settings_in, IrrelevantModels())

    result = assistant.answer("Qual é a pena para homicídio?")

    assert result.sufficient is False
    assert result.references == []
    assert "não vou responder" in result.answer


def test_grounded_answer_keeps_references_and_flags_unknown_citations(settings_in: Settings) -> None:
    class CitingModels(FakeModels):
        def generate(self, messages, temperature=0.1):
            if messages[0]["content"] == RELEVANCE_SYSTEM_PROMPT:
                return "SIM"
            return "Fundamento legal: Art. 26 e Art. 999."

    assistant = _assistant(settings_in, CitingModels())

    result = assistant.answer("Qual o prazo para reclamar de vício aparente?")

    assert result.sufficient is True
    assert {ref.article_id for ref in result.references} <= {"Art. 26", "Art. 36-A", "Art. 81", "Art. 90", "Art. 119"}
    assert result.unverified_citations == ["Art. 999"]


def test_distance_threshold_refuses_before_calling_the_model(settings_in: Settings) -> None:
    class ExplodingModels(FakeModels):
        def generate(self, messages, temperature=0.1):
            raise AssertionError("o modelo não deveria ser chamado")

    strict = Settings(**{**settings_in.__dict__, "max_distance": 0.0})
    assistant = _assistant(strict, ExplodingModels())

    assert assistant.answer("pergunta qualquer sobre outro assunto").sufficient is False
