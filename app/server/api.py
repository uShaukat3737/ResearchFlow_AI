"""HTTP API for the web UI. `api/index.py` exposes it as a Vercel Python function."""
import asyncio
import logging
import threading
import time
import uuid
from typing import Any, AsyncIterator, Callable, List, Optional

from fastapi import FastAPI, HTTPException
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field, field_validator

from app.graph.builder import create_research_graph
from app.memory.checkpoint import CheckpointerUnavailableError
from app.server.events import (
    EVENT_ERROR,
    EVENT_RESULT,
    EVENT_STAGE,
    EVENT_STAGE_STARTED,
    build_result,
    format_sse,
    summarize_stage,
)
from app.utils.llm_router import (
    PROVIDER_ANTHROPIC,
    PROVIDER_GOOGLE,
    PROVIDER_GROQ,
    PROVIDER_OLLAMA,
    PROVIDER_OPENAI,
    get_active_provider,
    get_configured_providers,
    provider_override,
)
from app.utils.ui_helpers import build_initial_inputs

logger = logging.getLogger(__name__)

PROVIDER_LABELS = {
    PROVIDER_OPENAI: "OpenAI",
    PROVIDER_ANTHROPIC: "Anthropic",
    PROVIDER_GOOGLE: "Google Gemini",
    PROVIDER_GROQ: "Groq",
    PROVIDER_OLLAMA: "Ollama (local)",
}

MAX_QUERY_CHARS = 4000
# An SSE comment keeps proxies from closing the stream during long LLM calls.
SSE_HEARTBEAT_SECONDS = 15.0
SSE_HEARTBEAT = ": keep-alive\n\n"
SSE_HEADERS = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}
PIPELINE_FAILURE_MESSAGE = "The research pipeline failed unexpectedly. Please try again."
STORAGE_UNAVAILABLE_MESSAGE = "Conversation storage is temporarily unavailable. Please try again shortly."
PROVIDER_NOT_CONFIGURED_MESSAGE = "The requested provider is not configured."


class ProviderOption(BaseModel):
    id: str
    label: str


class ProvidersResponse(BaseModel):
    providers: List[ProviderOption]
    # None means no provider is configured: the pipeline runs on offline mock data.
    default: Optional[str]


class SessionResponse(BaseModel):
    thread_id: str


class ResearchRequest(BaseModel):
    thread_id: uuid.UUID
    query: str = Field(max_length=MAX_QUERY_CHARS)
    provider: Optional[str] = None

    @field_validator("query")
    @classmethod
    def _query_not_blank(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("query must not be blank")
        return value

    @field_validator("thread_id")
    @classmethod
    def _thread_id_is_uuid4(cls, value: uuid.UUID) -> uuid.UUID:
        # Only random (v4) ids, as /api/sessions issues: predictable ids could collide across users.
        if value.version != 4:
            raise ValueError("thread_id must be a version 4 UUID")
        return value


def _run_research(graph: Any, thread_id: str, query: str, provider: Optional[str], emit: Callable[[str], None]) -> None:
    """Runs one turn of the pipeline, emitting SSE chunks. Executes in a worker thread."""
    started = time.monotonic()
    config = {"configurable": {"thread_id": thread_id}}
    try:
        # The override must wrap the whole run so every agent's LLM call sees it.
        with provider_override(provider):
            previous = graph.get_state(config).values or {}
            awaiting_clarification = previous.get("clarity_status") == "needs_clarification"
            inputs = build_initial_inputs(query, awaiting_clarification)
            # "tasks" announces each node as it starts (its result event is skipped);
            # "updates" carries the node's state changes once it completes.
            for mode, chunk in graph.stream(inputs, config, stream_mode=["tasks", "updates"]):
                if mode == "tasks":
                    if "result" not in chunk:
                        emit(format_sse(EVENT_STAGE_STARTED, {"node": chunk["name"]}))
                    continue
                for node, node_update in chunk.items():
                    emit(format_sse(EVENT_STAGE, summarize_stage(node, node_update)))
            final_state = graph.get_state(config).values or {}
            active_provider = get_active_provider()[0]
        elapsed_ms = int((time.monotonic() - started) * 1000)
        emit(format_sse(EVENT_RESULT, build_result(final_state, active_provider, elapsed_ms)))
    except Exception:
        # This thread is the request's top-level boundary: the full trace goes to the
        # server log and the client receives a generic message without internals.
        logger.exception("Research pipeline failed")
        emit(format_sse(EVENT_ERROR, {"message": PIPELINE_FAILURE_MESSAGE}))


async def _research_events(graph: Any, request: ResearchRequest) -> AsyncIterator[str]:
    loop = asyncio.get_running_loop()
    chunks: "asyncio.Queue[Optional[str]]" = asyncio.Queue()

    def emit(chunk: Optional[str]) -> None:
        try:
            loop.call_soon_threadsafe(chunks.put_nowait, chunk)
        except RuntimeError:
            logger.warning("Research event dropped: the event loop closed before the run finished")

    def worker() -> None:
        try:
            _run_research(graph, str(request.thread_id), request.query, request.provider, emit)
        finally:
            emit(None)

    # A dedicated thread (not the request's threadpool) keeps the provider override
    # in one context for the whole synchronous graph run.
    threading.Thread(target=worker, name="research-pipeline", daemon=True).start()
    while True:
        try:
            chunk = await asyncio.wait_for(chunks.get(), timeout=SSE_HEARTBEAT_SECONDS)
        except asyncio.TimeoutError:
            yield SSE_HEARTBEAT
            continue
        if chunk is None:
            return
        yield chunk


def create_api(graph_factory: Callable[[], Any] = create_research_graph) -> FastAPI:
    api = FastAPI(title="ResearchFlow AI", docs_url=None, redoc_url=None, openapi_url=None)

    # One compiled graph per process: its checkpointer holds conversation state (ADR-007).
    graph_lock = threading.Lock()
    graph_holder: dict = {}

    def get_graph() -> Any:
        with graph_lock:
            if "graph" not in graph_holder:
                graph_holder["graph"] = graph_factory()
            return graph_holder["graph"]

    @api.get("/api/providers", response_model=ProvidersResponse)
    def list_providers() -> ProvidersResponse:
        configured = get_configured_providers()
        return ProvidersResponse(
            providers=[ProviderOption(id=p, label=PROVIDER_LABELS[p]) for p in configured],
            default=configured[0] if configured else None,
        )

    @api.post("/api/sessions", response_model=SessionResponse, status_code=201)
    def create_session() -> SessionResponse:
        # Server-issued uuid4 (ADR-005): the thread id is the only boundary between
        # conversations in the shared checkpoint store, so it must be unguessable.
        return SessionResponse(thread_id=str(uuid.uuid4()))

    @api.post("/api/research")
    async def research(request: ResearchRequest) -> StreamingResponse:
        if request.provider is not None and request.provider not in get_configured_providers():
            raise HTTPException(status_code=400, detail=PROVIDER_NOT_CONFIGURED_MESSAGE)
        try:
            graph = await run_in_threadpool(get_graph)
        except CheckpointerUnavailableError as exc:
            # Specifics go to the server log only; nothing is cached, so the next request retries.
            logger.error("Research unavailable: %s", exc)
            raise HTTPException(status_code=503, detail=STORAGE_UNAVAILABLE_MESSAGE) from None
        return StreamingResponse(_research_events(graph, request), media_type="text/event-stream", headers=SSE_HEADERS)

    return api
