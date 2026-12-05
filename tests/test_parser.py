"""CDC HTML extraction and legal article identification."""

from __future__ import annotations

from pathlib import Path

import pytest

from conftest import SAMPLE_HTML
from rag import CDC_SOURCE, decode_cdc_bytes, extract_cited_articles, parse_articles

REAL_CDC = Path(__file__).resolve().parent.parent / "data" / "documents" / "l8078compilado.html"


def _by_id(articles):
    return {article.article_id: article for article in articles}


def test_identifies_articles_with_suffixes_and_hierarchy() -> None:
    articles = _by_id(parse_articles(SAMPLE_HTML, CDC_SOURCE))

    assert set(articles) == {"Art. 26", "Art. 36-A", "Art. 81", "Art. 90", "Art. 119"}
    assert articles["Art. 36-A"].number == 36
    assert articles["Art. 36-A"].suffix == "A"
    assert articles["Art. 26"].location == "TÍTULO I — Da Proteção"
    assert articles["Art. 36-A"].location == "TÍTULO I — Da Proteção › CAPÍTULO II — Da Responsabilidade"


def test_keeps_paragraphs_and_items_inside_the_article() -> None:
    article = _by_id(parse_articles(SAMPLE_HTML, CDC_SOURCE))["Art. 26"]

    assert article.body.startswith("Art. 26. O direito de reclamar")
    assert "I - trinta dias" in article.body
    assert "§ 1º Inicia-se" in article.body


def test_excludes_struck_text_and_records_it_in_status_notes() -> None:
    article = _by_id(parse_articles(SAMPLE_HTML, CDC_SOURCE))["Art. 26"]

    assert "Texto antigo riscado" not in article.body
    assert "Texto vigente do parágrafo" in article.body
    assert article.status == "vigente_com_marcacoes"
    assert "riscados" in article.status_notes


def test_status_follows_official_markers() -> None:
    articles = _by_id(parse_articles(SAMPLE_HTML, CDC_SOURCE))

    assert articles["Art. 81"].status == "vetado"
    assert articles["Art. 90"].status == "revogado"
    assert articles["Art. 36-A"].status == "vigente_com_marcacoes"
    assert "redação alterada" in articles["Art. 36-A"].status_notes
    assert articles["Art. 119"].status == "vigente"
    assert articles["Art. 119"].status_notes == ""


def test_stops_at_the_end_of_the_law() -> None:
    article = _by_id(parse_articles(SAMPLE_HTML, CDC_SOURCE))["Art. 119"]

    assert "Brasília" not in article.body
    assert "não substitui" not in article.body


def test_decodes_windows_1252_pages() -> None:
    raw = "TÍTULO I — Dos Direitos".encode("cp1252")
    assert decode_cdc_bytes(raw) == "TÍTULO I — Dos Direitos"


def test_extracts_cited_articles_from_answer_text() -> None:
    text = "Conforme o Art. 26 e o Art. 36-A, bem como o art. 6º, I."
    assert extract_cited_articles(text) == ["Art. 26", "Art. 36-A", "Art. 6"]


@pytest.mark.skipif(not REAL_CDC.exists(), reason="CDC not downloaded yet (run ingestion first)")
def test_real_cdc_contains_expected_articles() -> None:
    articles = parse_articles(decode_cdc_bytes(REAL_CDC.read_bytes()), CDC_SOURCE)
    ids = {article.article_id for article in articles}

    assert len(articles) == 130
    for expected in ["Art. 2", "Art. 6", "Art. 12", "Art. 26", "Art. 42", "Art. 42-A", "Art. 49", "Art. 104-A"]:
        assert expected in ids
