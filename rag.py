"""RAG pipeline for ChatCDC.

Covers: downloading the CDC, parsing it into articles, embedding and indexing,
semantic retrieval, prompt construction and grounded answer generation.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import unicodedata
from collections.abc import Callable, Iterator
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from threading import Event, Lock
from typing import Any

import httpx
import ollama
from bs4 import BeautifulSoup
from bs4.element import Tag
from dotenv import load_dotenv

from db_relacional import RelationalDatabase, utc_now
from db_vetorial import SearchHit, VectorDatabase

CDC_SOURCE_URL = "https://www.planalto.gov.br/ccivil_03/leis/l8078compilado.htm"
EMBEDDING_MODEL = "embeddinggemma-2:270m"
GENERATIVE_MODEL = "gemma3:4b"

# The official compiled text has about 130 articles; fewer means the page layout changed.
MIN_EXPECTED_ARTICLES = 100

DECREE_7962_URL = "https://www.planalto.gov.br/ccivil_03/_ato2011-2014/2013/decreto/d7962.htm"


@dataclass(frozen=True)
class Source:
    """One legal norm that can be ingested. ``norm`` is empty for the CDC itself."""

    key: str
    norm: str  # e.g. "Decreto 7.962/2013"; part of the article id, so ids never collide
    url: str
    min_articles: int | None  # None: use MIN_EXPECTED_ARTICLES
    filename: str


DECREE_SOURCES = {
    "dec7962": Source("dec7962", "Decreto 7.962/2013", DECREE_7962_URL, 9, "d7962.html"),
}

# Bump when the way articles become vectors changes, so the next ingestion reindexes.
INDEX_VERSION = "units-2"
# Bump when the context sent to the model changes, so cached answers are not reused.
PROMPT_VERSION = "excerpt-1"
# Room for four long articles (e.g. arts. 39 and 51) plus the answer, without truncation.
NUM_CTX = 8192
# Candidates fetched per wanted article, since several vectors can belong to one article.
CANDIDATES_PER_ARTICLE = 8

# Curated everyday vocabulary mapped to CDC articles (see README).
CONCEPTS_PATH = Path(__file__).resolve().parent / "concepts.json"
MAX_CONCEPT_ARTICLES = 2

# Google's documented EmbeddingGemma prompt formats.
DOCUMENT_PROMPT = "title: {title} | text: {text}"
QUERY_PROMPT = "task: search result | query: {query}"

INSUFFICIENT_CONTEXT_MESSAGE = (
    "Não encontrei dispositivos de defesa do consumidor, nas normas indexadas, suficientemente "
    "relacionados a esta pergunta, por isso não vou responder com base em suposições. "
    "Tente reformular a pergunta ou consulte o texto oficial: {source_url}"
)

SYSTEM_PROMPT = (
    "Você é o ChatCDC, um assistente que responde perguntas sobre o Código de Defesa "
    "do Consumidor (Lei nº 8.078/1990) e os decretos que o regulamentam.\n"
    "Regras obrigatórias:\n"
    "1. Use somente os dispositivos fornecidos no CONTEXTO. Não use conhecimento externo "
    "e não invente artigos, leis, prazos ou decisões judiciais.\n"
    "2. Se o CONTEXTO não responder à pergunta, diga claramente que as informações são "
    "insuficientes.\n"
    "3. Cite apenas artigos que aparecem no CONTEXTO, no formato \"Art. N\" para o CDC e "
    "\"Art. N do Decreto ...\" para artigos de decreto.\n"
    "4. Organize a resposta em duas partes: \"Fundamento legal:\" (artigos aplicáveis) e "
    "\"Explicação:\" (sua interpretação, em linguagem simples).\n"
    "5. Se algum dispositivo tiver status diferente de \"vigente\", mencione isso.\n"
    "6. Responda em português do Brasil."
)

RELEVANCE_SYSTEM_PROMPT = (
    "Você verifica se um texto legal responde a uma pergunta. Responda apenas SIM ou NAO."
)

_BROWSER_USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_0) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
)

_ARTICLE_RE = re.compile(r"^Art\.\s*(\d+)[º°o]?(?:\s*-\s*([A-Z]{1,2}))?\s*\.?")
_HEADING_RE = re.compile(r"^(TÍTULO|CAPÍTULO|SEÇÃO|Seção|SUBSEÇÃO|Subseção)\b")
_HEADING_LEVELS = {"TÍTULO": 0, "CAPÍTULO": 1, "SEÇÃO": 2, "Seção": 2, "SUBSEÇÃO": 3, "Subseção": 3}
_END_MARKERS = ("Brasília,", "Este texto não substitui")
_CITATION_RE = re.compile(r"\b[Aa]rt\.?\s*(\d+)(?:\s*-\s*([A-Z]{1,2})\b)?")
# Optional "º", paragraph or item between the article and the decree it belongs to.
_DECREE_AFTER_RE = re.compile(
    r"[º°]?(?:,\s*(?:§\s*\d+[º°]?|(?:inciso\s+)?[IVXL]+\b|al[ií]nea\s+\W?[a-z]\W?|par[aá]grafo\s+[uú]nico))*"
    r"(?:\s+do\s+caput)?,?\s*(?:\(|d[oe]\s+)Decreto\s*(?:n[º°.]*\s*)?(\d+\.\d+)"
)
_VETO_RE = re.compile(r"\(Vetad[oa]\)")


class RagError(Exception):
    """Base class for errors the HTTP layer reports to the client."""


class ModelUnavailableError(RagError):
    """Ollama is unreachable or the requested model failed."""


class IndexNotReadyError(RagError):
    """The CDC has not been ingested yet."""


class GenerationCancelled(RagError):
    """The client stopped waiting for the answer."""


class IngestionError(RagError):
    """The CDC could not be downloaded or parsed reliably."""


@dataclass(frozen=True)
class Settings:
    sqlite_path: Path
    chroma_path: Path
    documents_dir: Path
    source_url: str = CDC_SOURCE_URL
    top_k: int = 4
    # Cosine distance above which the best match is considered unrelated (0 = identical).
    # Calibrate with eval/run_eval.py; see README.
    max_distance: float = 0.35
    ollama_timeout: float = 180.0
    admin_token: str = ""

    @classmethod
    def from_env(cls) -> Settings:
        load_dotenv()
        data_dir = Path(os.getenv("CHATCDC_DATA_DIR", "data"))
        return cls(
            sqlite_path=Path(os.getenv("CHATCDC_SQLITE_PATH", str(data_dir / "chatcdc.db"))),
            chroma_path=Path(os.getenv("CHATCDC_CHROMA_PATH", str(data_dir / "chroma"))),
            documents_dir=Path(os.getenv("CHATCDC_DOCUMENTS_DIR", str(data_dir / "documents"))),
            source_url=os.getenv("CDC_SOURCE_URL", CDC_SOURCE_URL),
            top_k=int(os.getenv("CHATCDC_TOP_K", "4")),
            max_distance=float(os.getenv("CHATCDC_MAX_DISTANCE", "0.35")),
            ollama_timeout=float(os.getenv("OLLAMA_TIMEOUT", "180")),
            admin_token=os.getenv("ADMIN_TOKEN", ""),
        )


@dataclass(frozen=True)
class LegalArticle:
    """One article of the CDC, kept with its full text and hierarchy."""

    number: int
    suffix: str  # "" or a letter suffix such as "A" in "Art. 36-A"
    location: str  # e.g. "TÍTULO I — Da Política ... › CAPÍTULO I — ..."
    body: str  # literal article text, including its paragraphs, items and subsections
    status: str  # vigente | vigente_com_marcacoes | vetado | revogado
    status_notes: str
    source_key: str = "cdc"
    norm: str = ""
    parts: tuple[str, ...] = ()  # caput, then each paragraph, item or subsection

    def units(self) -> list[tuple[str, str]]:
        """(doc_id, text) pairs to embed: the whole article plus each of its parts.

        A long article gives one diluted vector, so each paragraph or item is also
        indexed on its own. Every unit points back to the same article.
        """
        units = [(self.doc_id, f"{self.article_id}. {self.body}")]
        if len(self.parts) > 1:
            units += [
                (f"{self.doc_id}#{index}", part)
                for index, part in enumerate(self.parts)
                if not _VETO_RE.search(part)
            ]
        return units

    @property
    def title(self) -> str:
        """Closest heading; the full hierarchy would dominate short units."""
        return self.location.split(" › ")[-1]

    @property
    def article_id(self) -> str:
        label = f"Art. {self.number}" + (f"-{self.suffix}" if self.suffix else "")
        return f"{label} ({self.norm})" if self.norm else label

    @property
    def doc_id(self) -> str:
        return f"{self.source_key}-art-{self.number}" + (f"-{self.suffix}" if self.suffix else "")

    @property
    def text_sha256(self) -> str:
        return hashlib.sha256(f"{self.location}\n{self.body}".encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class RetrievedArticle:
    article_id: str
    location: str
    body: str
    status: str
    status_notes: str
    source_url: str
    distance: float
    from_glossary: bool = False
    excerpt: str = ""  # paragraph or item that matched the question best


@dataclass(frozen=True)
class AnswerResult:
    answer: str
    sufficient: bool
    references: list[RetrievedArticle]
    unverified_citations: list[str]
    cached: bool = False


@dataclass(frozen=True)
class IngestionReport:
    source_url: str
    sha256: str
    articles_found: int
    articles_embedded: int
    articles_removed: int
    skipped: bool
    ingested_at: str | None


@dataclass
class _ArticleBuilder:
    number: int
    suffix: str
    location: str
    parts: list[str] = field(default_factory=list)
    struck: list[str] = field(default_factory=list)

    def build(self) -> LegalArticle:
        body = " ".join(self.parts)
        status, notes = _classify_status(body, self.struck)
        return LegalArticle(self.number, self.suffix, self.location, body, status, notes,
                            parts=tuple(self.parts))


def _clean(text: str) -> str:
    return re.sub(r"\s+", " ", text.replace("\xa0", " ")).strip()


def _extract_struck(paragraph: Tag) -> list[str]:
    """Remove struck-through fragments from the paragraph and return them."""
    fragments: list[str] = []
    for tag in paragraph.find_all(["s", "strike", "del"]):
        fragment = _clean(tag.get_text())
        if fragment:
            fragments.append(fragment)
        tag.decompose()
    return fragments


def _classify_status(body: str, struck: list[str]) -> tuple[str, str]:
    """Derive a legal status from markers in the official text.

    Nothing is assumed beyond the markers: when the source shows any mark of
    amendment, veto or strike-through, the article is flagged for verification.
    """
    if re.search(r"\(Revogad[oa]\)", body):
        return "revogado", "Indicado como revogado no texto oficial."
    rest = re.sub(r"^Art\.[^.]*\.\s*", "", body).strip()
    if re.fullmatch(r"\(Vetad[oa]\)\.?", rest):
        return "vetado", "Dispositivo vetado no texto oficial."

    markers: list[str] = []
    if _VETO_RE.search(body):
        markers.append("contém parágrafos ou incisos vetados")
    if "Redação dada" in body:
        markers.append("contém redação alterada por lei posterior")
    if "Incluíd" in body:
        markers.append("contém dispositivos incluídos por lei posterior")
    if struck:
        shown = "; ".join(fragment[:80] for fragment in struck[:3])
        markers.append(f"contém trechos riscados na fonte, excluídos deste texto: {shown}")
    if markers:
        return (
            "vigente_com_marcacoes",
            "; ".join(markers) + ". Confira a redação atual no texto oficial.",
        )
    return "vigente", ""


def _unit_hash(title: str, text: str) -> str:
    return hashlib.sha256(f"{INDEX_VERSION}\n{title}\n{text}".encode("utf-8")).hexdigest()


def _fold(text: str) -> str:
    """Lowercase without accents, with single spaces, for glossary matching."""
    decomposed = unicodedata.normalize("NFKD", text.casefold())
    return " ".join("".join(c for c in decomposed if not unicodedata.combining(c)).split())


def match_concepts(question: str, concepts: list[dict[str, Any]]) -> list[str]:
    """Articles the glossary links to terms present (as whole words) in the question."""
    folded = _fold(question)
    articles: list[str] = []
    for concept in concepts:
        if any(re.search(rf"\b{re.escape(_fold(term))}\b", folded) for term in concept["terms"]):
            articles += [a for a in concept["articles"] if a not in articles]
    return articles[:MAX_CONCEPT_ARTICLES]


def parse_cdc_html(html: str) -> list[LegalArticle]:
    """Parse the official CDC HTML into articles that keep their chapter hierarchy.

    Each article contains its own paragraphs (§), items (I, II, ...) and subsections
    (a, b, ...). Struck-through text is excluded from the body and recorded as a status note.
    """
    soup = BeautifulSoup(html, "html.parser")
    levels: list[str | None] = [None, None, None, None]
    pending_heading_level: int | None = None
    current: _ArticleBuilder | None = None
    articles: list[LegalArticle] = []
    seen_ids: set[str] = set()

    def flush() -> None:
        nonlocal current
        if current is None:
            return
        article = current.build()
        if article.doc_id in seen_ids:
            raise IngestionError(f"Artigo duplicado no texto oficial: {article.article_id}")
        seen_ids.add(article.doc_id)
        articles.append(article)
        current = None

    for paragraph in soup.find_all("p"):
        struck = _extract_struck(paragraph)
        text = _clean(paragraph.get_text())
        if current is not None and struck:
            current.struck.extend(struck)
        if not text:
            continue
        if text.startswith(_END_MARKERS):
            break

        article_match = _ARTICLE_RE.match(text)
        heading_match = _HEADING_RE.match(text)

        if heading_match:
            flush()
            level = _HEADING_LEVELS[heading_match.group(1)]
            levels[level] = text
            for deeper in range(level + 1, len(levels)):
                levels[deeper] = None
            pending_heading_level = level
            continue

        if article_match is None and pending_heading_level is not None:
            # The line after a heading carries its name, e.g. "Da Proteção Contratual".
            levels[pending_heading_level] = f"{levels[pending_heading_level]} — {text}"
            pending_heading_level = None
            continue
        pending_heading_level = None

        if article_match:
            flush()
            location = " › ".join(level for level in levels if level)
            current = _ArticleBuilder(
                number=int(article_match.group(1)),
                suffix=article_match.group(2) or "",
                location=location,
                parts=[text],
            )
        elif current is not None:
            current.parts.append(text)

    flush()
    return articles


def decode_cdc_bytes(raw: bytes) -> str:
    """Decode the planalto.gov.br page. It is usually Windows-1252/ISO-8859-1, not UTF-8."""
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("cp1252", errors="replace")


def download_cdc(url: str) -> bytes:
    """Download the official CDC page."""
    try:
        response = httpx.get(
            url,
            headers={"User-Agent": _BROWSER_USER_AGENT},
            timeout=60.0,
            follow_redirects=True,
        )
        response.raise_for_status()
    except httpx.HTTPError as error:
        raise IngestionError(f"Falha ao baixar o CDC de {url}: {error}") from error
    return response.content


def extract_cited_articles(text: str) -> list[str]:
    """Return the unique articles mentioned in an answer, in order.

    A citation followed by a decree number keeps it: "Art. 5 do Decreto 7.962/2013"
    and "Art. 5 (Decreto 7.962/2013)" both become "Art. 5 (Decreto 7.962/2013)".
    """
    seen: list[str] = []
    for match in _CITATION_RE.finditer(text):
        article_id = f"Art. {int(match.group(1))}" + (f"-{match.group(2)}" if match.group(2) else "")
        decree = _DECREE_AFTER_RE.match(text, match.end())
        if decree:
            number = decree.group(1)
            norm = next((src.norm for src in DECREE_SOURCES.values() if number in src.norm), f"Decreto {number}")
            article_id += f" ({norm})"
        if article_id not in seen:
            seen.append(article_id)
    return seen


def unverified_citations(text: str, retrieved_ids: list[str]) -> list[str]:
    """Citations not backed by a retrieved article.

    A citation naming a decree must match exactly. A bare "Art. N" is accepted if any
    retrieved norm has that number, because the model does not always repeat the norm.
    """
    known = set(retrieved_ids)
    bare = {article_id.split(" (")[0] for article_id in retrieved_ids}
    return [
        cited for cited in extract_cited_articles(text)
        if cited not in known and (" (" in cited or cited not in bare)
    ]


def build_messages(question: str, articles: list[RetrievedArticle]) -> list[dict[str, str]]:
    """Build the chat messages sent to Gemma. The context is the literal legal text."""
    blocks = [
        f"[{article.article_id} | status: {article.status}]\n{article.body}"
        + (f"\nTRECHO MAIS PRÓXIMO DA PERGUNTA: {article.excerpt}" if article.excerpt else "")
        for article in articles
    ]
    context = "\n\n".join(blocks)
    return [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": f"CONTEXTO:\n{context}\n\nPERGUNTA: {question}"},
    ]


def build_relevance_messages(question: str, articles: list[RetrievedArticle]) -> list[dict[str, str]]:
    """Yes/no gate: does the retrieved text really address the question?"""
    context = "\n\n".join(f"[{article.article_id}]\n{article.body}" for article in articles)
    return [
        {"role": "system", "content": RELEVANCE_SYSTEM_PROMPT},
        {
            "role": "user",
            "content": (
                f"TEXTO:\n{context}\n\nPERGUNTA: {question}\n\n"
                "O TEXTO trata diretamente do assunto da pergunta, a ponto de permitir respondê-la? "
                "Responda SIM ou NAO."
            ),
        },
    ]


class OllamaModels:
    """Embeddings and text generation through a local Ollama server."""

    _BATCH_SIZE = 8

    def __init__(self, timeout: float) -> None:
        self._client = ollama.Client(timeout=timeout)

    def is_available(self) -> bool:
        try:
            self._client.list()
        except (ollama.ResponseError, httpx.HTTPError, ConnectionError):
            return False
        return True

    def _embed(self, inputs: list[str]) -> list[list[float]]:
        try:
            response = self._client.embed(model=EMBEDDING_MODEL, input=inputs)
        except (ollama.ResponseError, httpx.HTTPError, ConnectionError) as error:
            raise ModelUnavailableError(f"Falha no modelo de embedding: {error}") from error
        return [list(vector) for vector in response["embeddings"]]

    def embed_documents(self, documents: list[tuple[str, str]]) -> list[list[float]]:
        """Embed (title, text) pairs."""
        vectors: list[list[float]] = []
        for start in range(0, len(documents), self._BATCH_SIZE):
            batch = documents[start : start + self._BATCH_SIZE]
            vectors.extend(self._embed(
                [DOCUMENT_PROMPT.format(title=title or "none", text=text) for title, text in batch]
            ))
        return vectors

    def embed_query(self, question: str) -> list[float]:
        return self._embed([QUERY_PROMPT.format(query=question)])[0]

    def generate(self, messages: list[dict[str, str]], temperature: float = 0.1) -> str:
        try:
            response = self._client.chat(
                model=GENERATIVE_MODEL,
                messages=messages,
                options={"temperature": temperature, "num_ctx": NUM_CTX},
            )
        except (ollama.ResponseError, httpx.HTTPError, ConnectionError) as error:
            raise ModelUnavailableError(f"Falha no modelo generativo: {error}") from error
        return response.message.content or ""

    def generate_stream(self, messages: list[dict[str, str]], temperature: float = 0.1) -> Iterator[str]:
        """Yield the answer in pieces. Closing the iterator stops the generation."""
        try:
            for part in self._client.chat(
                model=GENERATIVE_MODEL,
                messages=messages,
                options={"temperature": temperature, "num_ctx": NUM_CTX},
                stream=True,
            ):
                if part.message.content:
                    yield part.message.content
        except (ollama.ResponseError, httpx.HTTPError, ConnectionError) as error:
            raise ModelUnavailableError(f"Falha no modelo generativo: {error}") from error


class CDCAssistant:
    """Coordinates ingestion and question answering. All model calls run one at a time."""

    def __init__(
        self,
        settings: Settings,
        db: RelationalDatabase,
        vectors: VectorDatabase,
        models: OllamaModels,
        fetch: Callable[[str], bytes] = download_cdc,
    ) -> None:
        self._settings = settings
        self._db = db
        self._vectors = vectors
        self._models = models
        self._fetch = fetch
        self._lock = Lock()
        self._concepts = json.loads(CONCEPTS_PATH.read_text(encoding="utf-8"))

    @property
    def indexed_articles(self) -> int:
        return self._db.count_provisions()

    def ollama_available(self) -> bool:
        return self._models.is_available()

    def source(self, key: str) -> Source | None:
        if key == "cdc":
            return Source("cdc", "", self._settings.source_url, None, "l8078compilado.html")
        return DECREE_SOURCES.get(key)

    def ingest(self, force: bool = False, source_key: str = "cdc") -> IngestionReport:
        """Download, parse and index one norm. Unchanged articles are not re-embedded.

        Only the entries of that norm are replaced or removed.
        """
        source = self.source(source_key)
        if source is None:
            raise IngestionError(f"Fonte desconhecida: {source_key}")
        prefix = f"{source.key}-art-"
        with self._lock:
            raw = self._fetch(source.url)
            digest = hashlib.sha256(raw + INDEX_VERSION.encode()).hexdigest()
            self._save_source(raw, source.filename)

            last = self._db.latest_ingestion(source.url)
            if (
                not force
                and last is not None
                and last["sha256"] == digest
                and any(doc_id.startswith(prefix) for doc_id in self._vectors.existing_hashes())
                and self._db.count_provisions(prefix) > 0
            ):
                return IngestionReport(
                    source_url=source.url,
                    sha256=digest,
                    articles_found=last["articles_found"],
                    articles_embedded=0,
                    articles_removed=0,
                    skipped=True,
                    ingested_at=last["ingested_at"],
                )

            articles = parse_cdc_html(decode_cdc_bytes(raw))
            minimum = source.min_articles or MIN_EXPECTED_ARTICLES
            if len(articles) < minimum:
                raise IngestionError(
                    f"Foram encontrados apenas {len(articles)} artigos; o layout da fonte pode ter mudado."
                )
            if source.norm:
                articles = [
                    replace(article, source_key=source.key, norm=source.norm,
                            location=article.location or source.norm)
                    for article in articles
                ]

            existing = self._vectors.existing_hashes("unit_sha256")
            units = [
                (doc_id, text, article, _unit_hash(article.title, text))
                for article in articles
                for doc_id, text in article.units()
            ]
            pending = [unit for unit in units if existing.get(unit[0]) != unit[3]]
            embeddings = self._models.embed_documents([(a.title, text) for _, text, a, _ in pending])
            self._vectors.upsert(
                doc_ids=[doc_id for doc_id, _, _, _ in pending],
                embeddings=embeddings,
                documents=[text for _, text, _, _ in pending],
                metadatas=[self._metadata(a, source) | {"unit_sha256": h} for _, _, a, h in pending],
            )
            # Units whose article metadata changed but text did not still need the new article hash.
            self._vectors.update_metadata({
                doc_id: self._metadata(a, source) | {"unit_sha256": h} for doc_id, _, a, h in units
            })
            removed = self._vectors.delete_missing({unit[0] for unit in units}, prefix)
            version = self._db.record_ingestion(source.url, digest, len(articles))
            self._db.sync_provisions(
                [self._catalog_row(article, source) for article in articles], version, prefix
            )
            ingested_at = utc_now()
            self._db.clear_answer_cache()

            return IngestionReport(
                source_url=source.url,
                sha256=digest,
                articles_found=len(articles),
                articles_embedded=len({unit[2].doc_id for unit in pending}),
                articles_removed=removed,
                skipped=False,
                ingested_at=ingested_at,
            )

    def _catalog_row(self, article: LegalArticle, source: Source) -> dict[str, Any]:
        return {
            "article_id": article.article_id,
            "doc_id": article.doc_id,
            "location": article.location,
            "body": article.body,
            "status": article.status,
            "status_notes": article.status_notes,
            "source_url": source.url,
            "text_sha256": article.text_sha256,
        }

    def _metadata(self, article: LegalArticle, source: Source) -> dict[str, Any]:
        return {
            "article_id": article.article_id,
            "number": article.number,
            "suffix": article.suffix,
            "location": article.location,
            "status": article.status,
            "status_notes": article.status_notes,
            "source_url": source.url,
            "text_sha256": article.text_sha256,
            "indexed_at": utc_now(),
        }

    def _save_source(self, raw: bytes, filename: str) -> None:
        self._settings.documents_dir.mkdir(parents=True, exist_ok=True)
        (self._settings.documents_dir / filename).write_bytes(raw)

    def retrieve(self, question: str) -> list[RetrievedArticle]:
        """Return the nearest provisions that are confirmed by the canonical catalogue.

        A hit is kept only if the catalogue has the same article with the same text hash.
        The reference's text, location and status always come from the catalogue.
        """
        if self._vectors.count() == 0:
            raise IndexNotReadyError("O CDC ainda não foi indexado. Execute a ingestão antes de perguntar.")
        query_vector = self._models.embed_query(question)
        # Keep the best-ranked unit of each article, up to top_k distinct articles.
        best: dict[str, SearchHit] = {}
        for hit in self._vectors.search(query_vector, self._settings.top_k * CANDIDATES_PER_ARTICLE):
            best.setdefault(str(hit.metadata["article_id"]), hit)
        # Glossary articles come first; the rest are the nearest by vector similarity.
        pinned = match_concepts(question, self._concepts)
        ranked = pinned + [article_id for article_id in best if article_id not in pinned]
        catalog = self._db.get_provisions(ranked)
        retrieved: list[RetrievedArticle] = []
        for article_id in ranked:
            if len(retrieved) == self._settings.top_k:
                break
            row = catalog.get(article_id)
            hit = best.get(article_id)
            if row is None or (hit and row["text_sha256"] != hit.metadata.get("text_sha256")):
                continue  # not in the catalogue, or index and catalogue disagree: do not cite it
            retrieved.append(
                RetrievedArticle(
                    article_id=row["article_id"],
                    location=row["location"],
                    body=row["body"],
                    status=row["status"],
                    status_notes=row["status_notes"],
                    source_url=row["source_url"],
                    distance=hit.distance if hit else 1.0,
                    from_glossary=article_id in pinned,
                    excerpt=hit.document if hit and "#" in hit.doc_id and hit.document in row["body"] else "",
                )
            )
        return retrieved

    def answer(
        self,
        question: str,
        use_cache: bool = True,
        on_event: Callable[[str, str], None] | None = None,
        cancel: Event | None = None,
    ) -> AnswerResult:
        """Answer a question grounded in retrieved CDC articles, or refuse if none are relevant.

        ``on_event(kind, text)`` receives "status" updates and "token" pieces of the answer.
        Setting ``cancel`` raises GenerationCancelled at the next checkpoint.
        An identical question over the same corpus and settings is served from the cache.
        """

        def checkpoint(status: str | None = None) -> None:
            if cancel is not None and cancel.is_set():
                raise GenerationCancelled("Geração interrompida.")
            if status and on_event:
                on_event("status", status)

        key = self._cache_key(question)
        if use_cache and (cached := self._db.get_cached_answer(key)):
            references = [RetrievedArticle(**item) for item in cached.pop("references")]
            return replace(AnswerResult(references=references, **cached), cached=True)

        with self._lock:
            checkpoint("Buscando artigos no CDC…")
            retrieved = self.retrieve(question)
            if not retrieved or (
                not retrieved[0].from_glossary and retrieved[0].distance > self._settings.max_distance
            ):
                result = self._refusal()
            else:
                checkpoint("Verificando se os artigos respondem à pergunta…")
                relevance = self._models.generate(
                    build_relevance_messages(question, retrieved), temperature=0.0
                )
                if not relevance.strip().upper().startswith("SIM"):
                    result = self._refusal()
                else:
                    checkpoint("Redigindo a resposta…")
                    text = self._write(build_messages(question, retrieved), on_event, checkpoint)
                    result = AnswerResult(
                        answer=text,
                        sufficient=True,
                        references=retrieved,
                        unverified_citations=unverified_citations(text, [a.article_id for a in retrieved]),
                    )
            checkpoint()
            if result.answer:
                self._db.put_cached_answer(key, asdict(result))
            return result

    def _write(
        self,
        messages: list[dict[str, str]],
        on_event: Callable[[str, str], None] | None,
        checkpoint: Callable[[], None],
    ) -> str:
        if on_event is None:
            return self._models.generate(messages).strip()
        pieces: list[str] = []
        for piece in self._models.generate_stream(messages):
            checkpoint()
            pieces.append(piece)
            on_event("token", piece)
        return "".join(pieces).strip()

    def _refusal(self) -> AnswerResult:
        return AnswerResult(
            answer=INSUFFICIENT_CONTEXT_MESSAGE.format(source_url=self._settings.source_url),
            sufficient=False,
            references=[],
            unverified_citations=[],
        )

    def _cache_key(self, question: str) -> str:
        last = self._db.latest_ingestion()
        parts = [
            " ".join(question.split()).casefold(),
            last["id"] if last else 0,
            EMBEDDING_MODEL,
            GENERATIVE_MODEL,
            PROMPT_VERSION,
            SYSTEM_PROMPT,
            RELEVANCE_SYSTEM_PROMPT,
            self._settings.top_k,
            self._settings.max_distance,
            self._concepts,
        ]
        return hashlib.sha256(json.dumps(parts, ensure_ascii=False).encode("utf-8")).hexdigest()
