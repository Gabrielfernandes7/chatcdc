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


def test_retrieval_drops_hits_whose_text_disagrees_with_the_catalogue(settings_in: Settings) -> None:
    import sqlite3

    assistant = _assistant(settings_in, FakeModels())
    with sqlite3.connect(settings_in.sqlite_path) as conn:
        conn.execute("UPDATE provisions SET text_sha256 = 'divergente'")

    assert assistant.retrieve("Qual o prazo para reclamar de vício aparente?") == []


def test_references_take_text_and_status_from_the_catalogue(settings_in: Settings) -> None:
    import sqlite3

    assistant = _assistant(settings_in, FakeModels())
    with sqlite3.connect(settings_in.sqlite_path) as conn:
        conn.execute("UPDATE provisions SET status = 'revogado' WHERE article_id = 'Art. 26'")

    retrieved = assistant.retrieve("Qual o prazo para reclamar de vício aparente?")
    art26 = [article for article in retrieved if article.article_id == "Art. 26"]

    assert art26 and art26[0].status == "revogado"


class CountingModels(FakeModels):
    calls = 0

    def generate(self, messages, temperature=0.1):
        self.calls += 1
        return super().generate(messages, temperature)


def test_identical_question_is_served_from_cache_until_reindexed(settings_in: Settings) -> None:
    models = CountingModels()
    assistant = _assistant(settings_in, models)

    first = assistant.answer("Qual o prazo para reclamar?")
    second = assistant.answer("  qual o PRAZO para reclamar? ")
    calls_after_hit = models.calls
    assistant.answer("Qual o prazo para reclamar?", use_cache=False)
    assistant.ingest(force=True)
    after_reindex = assistant.answer("Qual o prazo para reclamar?")

    assert first.cached is False and second.cached is True
    assert second.answer == first.answer and second.references == first.references
    assert calls_after_hit == 2  # relevance gate + answer, only once
    assert after_reindex.cached is False


def test_cancelled_generation_raises_and_is_not_cached(settings_in: Settings) -> None:
    from threading import Event

    assistant = _assistant(settings_in, FakeModels())
    cancel = Event()

    def on_event(kind: str, text: str) -> None:
        if kind == "token":
            cancel.set()

    with pytest.raises(rag.GenerationCancelled):
        assistant.answer("Qual o prazo para reclamar?", on_event=on_event, cancel=cancel)

    assert assistant.answer("Qual o prazo para reclamar?").cached is False


DECREE_HTML = "<html><body>" + "".join(
    f"<p>Art. {n}º Regra {n} do comércio eletrônico.</p>" for n in range(1, 10)
) + "</body></html>"


def test_decree_ingestion_does_not_collide_with_or_remove_the_cdc(settings_in: Settings) -> None:
    assistant = _assistant(settings_in, FakeModels())
    assistant._fetch = lambda url: (DECREE_HTML if url == rag.DECREE_7962_URL else SAMPLE_HTML).encode()

    report = assistant.ingest(source_key="dec7962")
    assert report.articles_found == 9
    assert assistant.indexed_articles == 5 + 9

    assistant.ingest(force=True)  # re-ingesting the CDC keeps the decree
    assert assistant.indexed_articles == 14
    assert assistant.ingest(source_key="dec7962").skipped is True


def test_citations_distinguish_the_norm() -> None:
    text = "Art. 5º do Decreto nº 7.962/2013 e Art. 49. Também Art. 2 (Decreto 7.962/2013)."
    assert rag.extract_cited_articles(text) == [
        "Art. 5 (Decreto 7.962/2013)", "Art. 49", "Art. 2 (Decreto 7.962/2013)"]
    retrieved = ["Art. 49", "Art. 5 (Decreto 7.962/2013)"]
    assert rag.unverified_citations("Art. 5 e Art. 49", retrieved) == []
    assert rag.unverified_citations("Art. 49 do Decreto 7.962/2013", retrieved) == [
        "Art. 49 (Decreto 7.962/2013)"]


def test_citation_with_item_and_caput_keeps_the_decree() -> None:
    text = "Art. 4º, inciso V do caput do Decreto 7.962/2013."
    assert rag.extract_cited_articles(text) == ["Art. 4 (Decreto 7.962/2013)"]
