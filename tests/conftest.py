"""Shared fixtures: a small CDC-shaped HTML sample and a deterministic fake model client."""

from __future__ import annotations

import math
from pathlib import Path

import pytest

from rag import RELEVANCE_SYSTEM_PROMPT, LegalArticle, Settings

SAMPLE_HTML = """<html><body>
<p>LEI Nº 8.078, DE 11 DE SETEMBRO DE 1990</p>
<p align="center">TÍTULO I</p>
<p align="center">Da Proteção</p>
<p class="Artigo">Art. 26. O direito de reclamar pelos vícios aparentes ou de fácil constatação caduca em:</p>
<p>I - trinta dias, tratando-se de fornecimento de serviço e de produtos não duráveis;</p>
<p>§ 1º Inicia-se a contagem do prazo (Vetado).</p>
<p>§ 2º <s>Texto antigo riscado</s> Texto vigente do parágrafo.</p>
<p align="center">CAPÍTULO II</p>
<p align="center">Da Responsabilidade</p>
<p>Art. 36-A. Texto com alteração legislativa. (Redação dada pela Lei nº 1.000, de 2000)</p>
<p>Art. 81. (Vetado).</p>
<p>Art. 90. (Revogado).</p>
<p>Art. 119. Revogam-se as disposições em contrário.</p>
<p>Brasília, 11 de setembro de 1990.</p>
<p>Este texto não substitui o publicado no DOU.</p>
</body></html>"""


def _embed(text: str) -> list[float]:
    """Bag-of-letters vector: deterministic, and similar texts give similar vectors."""
    counts = [0.01] * 26
    for char in text.lower():
        if "a" <= char <= "z":
            counts[ord(char) - ord("a")] += 1.0
    norm = math.sqrt(sum(value * value for value in counts))
    return [value / norm for value in counts]


class FakeModels:
    """Stands in for Ollama in tests: no network, no model downloads."""

    def __init__(self, available: bool = True) -> None:
        self._available = available

    def is_available(self) -> bool:
        return self._available

    def embed_documents(self, articles: list[LegalArticle]) -> list[list[float]]:
        return [_embed(f"{article.article_id} {article.body}") for article in articles]

    def embed_query(self, question: str) -> list[float]:
        return _embed(question)

    def generate(self, messages: list[dict[str, str]], temperature: float = 0.1) -> str:
        if messages[0]["content"] == RELEVANCE_SYSTEM_PROMPT:
            return "SIM"
        return "Fundamento legal:\nArt. 26.\nExplicação: prazo decadencial (gerado pelo teste)."

    def generate_stream(self, messages: list[dict[str, str]], temperature: float = 0.1):
        text = self.generate(messages, temperature)
        yield from (text[start : start + 10] for start in range(0, len(text), 10))


@pytest.fixture
def settings_in(tmp_path: Path) -> Settings:
    return Settings(
        sqlite_path=tmp_path / "db" / "chatcdc.db",
        chroma_path=tmp_path / "chroma",
        documents_dir=tmp_path / "documents",
        source_url="https://example.test/l8078.htm",
        top_k=3,
        max_distance=1.0,
        admin_token="secret-token",
    )


def make_article(number: int = 26, body: str = "Art. 26. Texto.") -> LegalArticle:
    return LegalArticle(
        number=number,
        suffix="",
        location="TÍTULO I — Da Proteção",
        body=body,
        status="vigente",
        status_notes="",
    )

