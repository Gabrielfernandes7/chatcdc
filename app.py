"""FastAPI application: routes, request/response validation and HTTP error mapping."""

from __future__ import annotations

import asyncio
import hmac
import json
import logging
import queue
import threading
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import asdict
from pathlib import Path
from typing import Any, Literal

from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel, Field, field_validator
from pypugjs.ext.jinja import PyPugJSExtension

from db_relacional import RelationalDatabase
from db_vetorial import VectorDatabase
from rag import (
    AnswerResult,
    CDCAssistant,
    GenerationCancelled,
    IndexNotReadyError,
    IngestionError,
    ModelUnavailableError,
    OllamaModels,
    RagError,
    Settings,
)

logger = logging.getLogger("chatcdc")
BASE_DIR = Path(__file__).resolve().parent
# The page loads only its own files; no inline scripts or third-party origins.
PAGE_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'self'; img-src 'self' data:; object-src 'none'; "
        "base-uri 'none'; frame-ancestors 'none'; form-action 'self'"
    ),
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
}
templates = Jinja2Templates(directory=BASE_DIR / "views")
# Renders the .pug templates with pypugjs' Jinja2 extension (no Node.js involved).
templates.env.add_extension(PyPugJSExtension)


class ReferenceOut(BaseModel):
    article_id: str
    location: str
    text: str = Field(description="Texto literal do artigo, como consta na fonte oficial.")
    status: str
    status_notes: str
    source_url: str
    distance: float


class AnswerDetails(BaseModel):
    sufficient: bool
    references: list[ReferenceOut]
    unverified_citations: list[str]
    cached: bool = False


class ChatRequest(BaseModel):
    session_id: str | None = Field(default=None, max_length=64)
    question: str = Field(min_length=3, max_length=1000)
    use_cache: bool = True


class ChatResponse(BaseModel):
    session_id: str
    answer: str = Field(description="Interpretação gerada por IA, não é texto legal.")
    details: AnswerDetails


class MessageOut(BaseModel):
    role: Literal["user", "assistant"]
    content: str
    created_at: str
    details: AnswerDetails | None = None


class HistoryResponse(BaseModel):
    session_id: str
    messages: list[MessageOut]


class IngestRequest(BaseModel):
    force: bool = False


class IngestResponse(BaseModel):
    source_url: str
    sha256: str
    articles_found: int
    articles_embedded: int
    articles_removed: int
    skipped: bool
    ingested_at: str | None


class SessionSummary(BaseModel):
    session_id: str
    title: str
    created_at: str
    updated_at: str
    message_count: int


class SessionTitle(BaseModel):
    title: str = Field(min_length=1, max_length=80)

    @field_validator("title", mode="before")
    @classmethod
    def _collapse_spaces(cls, value: Any) -> Any:
        return " ".join(value.split()) if isinstance(value, str) else value


class SessionCreate(BaseModel):
    title: str | None = Field(default=None, max_length=80)


class SessionsResponse(BaseModel):
    sessions: list[SessionSummary]


class HealthResponse(BaseModel):
    status: Literal["ok", "degraded"]
    ollama_reachable: bool
    indexed_articles: int


def _details_from_result(result: AnswerResult) -> AnswerDetails:
    return AnswerDetails(
        sufficient=result.sufficient,
        references=[
            ReferenceOut(
                article_id=ref.article_id,
                location=ref.location,
                text=ref.body,
                status=ref.status,
                status_notes=ref.status_notes,
                source_url=ref.source_url,
                distance=round(ref.distance, 4),
            )
            for ref in result.references
        ],
        unverified_citations=result.unverified_citations,
        cached=result.cached,
    )


def _check_session(db: RelationalDatabase, session_id: str | None) -> None:
    if session_id is not None and not db.session_exists(session_id):
        raise HTTPException(status_code=404, detail="Sessão não encontrada.")


def _store(db: RelationalDatabase, payload: ChatRequest, result: AnswerResult) -> ChatResponse:
    # The session may have been deleted while the answer was being generated.
    _check_session(db, payload.session_id)
    session_id = payload.session_id or db.create_session()
    details = _details_from_result(result)
    db.add_exchange(session_id, payload.question, result.answer, details.model_dump())
    return ChatResponse(session_id=session_id, answer=result.answer, details=details)


async def _stream_answer(
    db: RelationalDatabase, assistant: CDCAssistant, payload: ChatRequest
) -> AsyncIterator[str]:
    """Yield NDJSON events. The model runs in its own thread, which stops if the client leaves."""
    events: queue.Queue[dict[str, Any] | None] = queue.Queue()
    cancel = threading.Event()

    def work() -> None:
        try:
            result = assistant.answer(
                payload.question,
                use_cache=payload.use_cache,
                on_event=lambda kind, text: events.put({"type": kind, "text": text}),
                cancel=cancel,
            )
            events.put({"type": "done", **_store(db, payload, result).model_dump()})
        except GenerationCancelled:
            pass
        except (RagError, HTTPException) as error:
            events.put({"type": "error", "detail": getattr(error, "detail", None) or str(error)})
        except Exception:
            logger.exception("Falha ao gerar a resposta")
            events.put({"type": "error", "detail": "Erro interno ao gerar a resposta."})
        finally:
            events.put(None)

    threading.Thread(target=work, daemon=True).start()
    try:
        while (event := await asyncio.to_thread(events.get)) is not None:
            yield json.dumps(event, ensure_ascii=False) + "\n"
    finally:
        cancel.set()


def create_app(
    settings: Settings | None = None,
    models: OllamaModels | None = None,
    fetch: Callable[[str], bytes] | None = None,
) -> FastAPI:
    """Build the application. Tests can inject settings, a model client and a fetch function."""

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        active_settings = settings or Settings.from_env()
        db = RelationalDatabase(active_settings.sqlite_path)
        db.initialize()
        vectors = VectorDatabase(active_settings.chroma_path)
        assistant_kwargs: dict[str, Any] = {}
        if fetch is not None:
            assistant_kwargs["fetch"] = fetch
        app.state.settings = active_settings
        app.state.db = db
        app.state.assistant = CDCAssistant(
            settings=active_settings,
            db=db,
            vectors=vectors,
            models=models or OllamaModels(timeout=active_settings.ollama_timeout),
            **assistant_kwargs,
        )
        yield

    app = FastAPI(title="ChatCDC", version="0.1.0", lifespan=lifespan)

    @app.exception_handler(IndexNotReadyError)
    async def _index_not_ready(_: Request, error: IndexNotReadyError) -> JSONResponse:
        return JSONResponse(status_code=409, content={"detail": str(error)})

    @app.exception_handler(ModelUnavailableError)
    async def _model_unavailable(_: Request, error: ModelUnavailableError) -> JSONResponse:
        return JSONResponse(
            status_code=503,
            content={"detail": f"{error}. Verifique se o Ollama está em execução com os modelos instalados."},
        )

    @app.exception_handler(IngestionError)
    async def _ingestion_failed(_: Request, error: IngestionError) -> JSONResponse:
        return JSONResponse(status_code=502, content={"detail": str(error)})

    @app.exception_handler(RagError)
    async def _rag_error(_: Request, error: RagError) -> JSONResponse:
        return JSONResponse(status_code=500, content={"detail": str(error)})

    app.mount("/static", StaticFiles(directory=BASE_DIR / "static"), name="static")

    @app.get("/", response_class=HTMLResponse)
    def index(request: Request) -> Any:
        return templates.TemplateResponse(request, "index.pug", headers=PAGE_HEADERS)

    @app.get("/health", response_model=HealthResponse)
    def health(request: Request) -> HealthResponse:
        assistant: CDCAssistant = request.app.state.assistant
        reachable = assistant.ollama_available()
        return HealthResponse(
            status="ok" if reachable else "degraded",
            ollama_reachable=reachable,
            indexed_articles=assistant.indexed_articles,
        )

    @app.post("/admin/ingest/{source_key}", response_model=IngestResponse)
    def ingest_source(
        source_key: str,
        request: Request,
        body: IngestRequest | None = None,
        x_admin_token: str | None = Header(default=None),
    ) -> IngestResponse:
        expected = request.app.state.settings.admin_token
        if not expected:
            raise HTTPException(status_code=403, detail="Ingestão desabilitada: defina ADMIN_TOKEN.")
        if not hmac.compare_digest(x_admin_token or "", expected):
            raise HTTPException(status_code=401, detail="Token administrativo inválido.")
        assistant: CDCAssistant = request.app.state.assistant
        if assistant.source(source_key) is None:
            raise HTTPException(status_code=404, detail="Fonte desconhecida.")
        report = assistant.ingest(force=bool(body and body.force), source_key=source_key)
        return IngestResponse(**asdict(report))

    @app.post("/chat", response_model=ChatResponse)
    def chat(payload: ChatRequest, request: Request) -> ChatResponse:
        db: RelationalDatabase = request.app.state.db
        assistant: CDCAssistant = request.app.state.assistant
        _check_session(db, payload.session_id)
        result = assistant.answer(payload.question, use_cache=payload.use_cache)  # raises before storing
        return _store(db, payload, result)

    @app.post("/chat/stream")
    def chat_stream(payload: ChatRequest, request: Request) -> StreamingResponse:
        db: RelationalDatabase = request.app.state.db
        _check_session(db, payload.session_id)
        return StreamingResponse(
            _stream_answer(db, request.app.state.assistant, payload),
            media_type="application/x-ndjson",
            headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"},
        )

    @app.get("/sessions", response_model=SessionsResponse)
    def sessions(request: Request) -> SessionsResponse:
        db: RelationalDatabase = request.app.state.db
        return SessionsResponse(sessions=[SessionSummary(**row) for row in db.list_sessions()])

    @app.post("/sessions", response_model=SessionSummary, status_code=201)
    def create_session(request: Request, body: SessionCreate | None = None) -> SessionSummary:
        db: RelationalDatabase = request.app.state.db
        title = " ".join(body.title.split()) if body and body.title else None
        return SessionSummary(**db.get_session(db.create_session(title or None)))

    @app.patch("/sessions/{session_id}", response_model=SessionSummary)
    def rename_session(session_id: str, body: SessionTitle, request: Request) -> SessionSummary:
        db: RelationalDatabase = request.app.state.db
        if not db.rename_session(session_id, body.title):
            raise HTTPException(status_code=404, detail="Sessão não encontrada.")
        return SessionSummary(**db.get_session(session_id))

    @app.delete("/sessions/{session_id}", status_code=204)
    def delete_session(session_id: str, request: Request) -> None:
        db: RelationalDatabase = request.app.state.db
        if not db.delete_session(session_id):
            raise HTTPException(status_code=404, detail="Sessão não encontrada.")

    @app.get("/history/{session_id}", response_model=HistoryResponse)
    def history(session_id: str, request: Request) -> HistoryResponse:
        db: RelationalDatabase = request.app.state.db
        if not db.session_exists(session_id):
            raise HTTPException(status_code=404, detail="Sessão não encontrada.")
        messages = [
            MessageOut(
                role=message["role"],
                content=message["content"],
                created_at=message["created_at"],
                details=AnswerDetails(**message["details"]) if message["details"] else None,
            )
            for message in db.get_messages(session_id)
        ]
        return HistoryResponse(session_id=session_id, messages=messages)

    return app


app = create_app()
