"""HTTP API for the web UI. `api/index.py` exposes it as a Vercel Python function."""
import asyncio
import ipaddress
import logging
import math
import threading
import time
import uuid
from typing import Any, Callable, List, Optional

import anyio
from fastapi import FastAPI, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field, field_validator
from starlette.types import Receive, Scope, Send

from app.graph.builder import create_research_graph
from app import settings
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
from app.server.rate_limit import (
    SCOPE_GLOBAL,
    RateLimiter,
    RateLimitUnavailableError,
    create_rate_limiter,
)
from app.utils.llm_router import (
    PROVIDER_ANTHROPIC,
    PROVIDER_GOOGLE,
    PROVIDER_GROQ,
    PROVIDER_OLLAMA,
    PROVIDER_OPENAI,
    PROVIDER_OPENROUTER,
    get_active_provider,
    get_configured_providers,
    provider_override,
)
from app.utils.ui_helpers import build_initial_inputs

logger = logging.getLogger(__name__)

PROVIDER_LABELS = {
    PROVIDER_OPENAI: "OpenAI",
    PROVIDER_ANTHROPIC: "Anthropic",
    PROVIDER_OPENROUTER: "OpenRouter",
    PROVIDER_GOOGLE: "Google Gemini",
    PROVIDER_GROQ: "Groq",
    PROVIDER_OLLAMA: "Ollama (local)",
}

MAX_QUERY_CHARS = 4000
# Each run holds a worker thread and spends LLM and search quota; bound them per instance.
MAX_CONCURRENT_RUNS = 4
# An SSE comment keeps proxies from closing the stream during long LLM calls.
SSE_HEARTBEAT_SECONDS = 15.0
SSE_HEARTBEAT = ": keep-alive\n\n"
SSE_HEADERS = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}
# No new node starts after this many seconds, counted from the request's arrival, so the graph
# build and the rate limit check (ADR-010) spend the same budget. A node already running is bounded by its own
# timeouts (llm_router.*_TIMEOUT_SECONDS, tavily_search.TAVILY_TIMEOUT_SECONDS, no retries):
# the slowest, research, makes three LLM calls of up to 20s plus a 15s search, 75s. So a run
# ends within about 200 + 75 = 275s, under vercel.json's maxDuration of 300
# (test_worst_case_run_fits_inside_the_vercel_function_limit).
RUN_DEADLINE_SECONDS = 200.0
PIPELINE_FAILURE_MESSAGE = "The research pipeline failed unexpectedly. Please try again."
STORAGE_UNAVAILABLE_MESSAGE = "Conversation storage is temporarily unavailable. Please try again shortly."
PROVIDER_NOT_CONFIGURED_MESSAGE = "The requested provider is not configured."
THREAD_BUSY_MESSAGE = "A research run is already in progress for this session."
AT_CAPACITY_MESSAGE = "The research service is busy. Please try again in a moment."
RUN_TIMEOUT_MESSAGE = "The research took too long and was stopped. Try a narrower question or try again."
CLIENT_RATE_LIMITED_MESSAGE = "Too many research requests from your connection. Please try again in {wait}."
GLOBAL_RATE_LIMITED_MESSAGE = "The research service has reached its usage limit for today. Please try again in {wait}."
# Client address headers set by Vercel's edge, most specific first (ADR-010). Only trusted on
# Vercel: anywhere else no proxy overwrites them, so a client could choose its own address.
VERCEL_CLIENT_IP_HEADERS = ("x-vercel-forwarded-for", "x-real-ip", "x-forwarded-for")
UNKNOWN_CLIENT = "unknown"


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


def client_address(request: Request) -> str:
    """The address research runs are rate limited by (ADR-010)."""
    if settings.is_vercel():
        for header in VERCEL_CLIENT_IP_HEADERS:
            value = request.headers.get(header, "").split(",")[0].strip()
            if _is_ip_address(value):
                return value
    return request.client.host if request.client else UNKNOWN_CLIENT


def _is_ip_address(value: str) -> bool:
    try:
        ipaddress.ip_address(value)
    except ValueError:
        return False
    return True


def _format_wait(seconds: int) -> str:
    minutes = max(1, math.ceil(seconds / 60))
    if minutes < 120:
        return f"{minutes} minute{'s' if minutes != 1 else ''}"
    return f"{math.ceil(minutes / 60)} hours"


def _run_research(
    graph: Any,
    thread_id: str,
    query: str,
    provider: Optional[str],
    emit: Callable[[str], None],
    cancelled: threading.Event,
    started: Optional[float] = None,
) -> Optional[str]:
    """Runs one turn of the pipeline in a worker thread, emitting progress SSE chunks.

    Returns the final chunk (result or error) instead of emitting it, so the caller can
    release the run's thread and slot before the client learns the run is over. Returns
    None once `cancelled` is set (the client disconnected): the node already running
    finishes, and the checkpoint stays at the last completed node.

    `started` is when the request arrived (time.monotonic()), so the deadline also covers the
    graph build and rate limit check that ran before the pipeline (ADR-010). Defaults to now.
    """
    started = time.monotonic() if started is None else started
    config = {"configurable": {"thread_id": thread_id}}
    try:
        # The override must wrap the whole run so every agent's LLM call sees it.
        with provider_override(provider):
            previous = graph.get_state(config).values or {}
            awaiting_clarification = previous.get("clarity_status") == "needs_clarification"
            inputs = build_initial_inputs(query, awaiting_clarification)
            # The result is assembled from this run's own updates, never re-read from the
            # checkpoint, which another run on the same thread could have advanced.
            run_values = {key: value for key, value in inputs.items() if key != "messages"}
            # "tasks" announces each node as it starts (its result event is skipped);
            # "updates" carries the node's state changes once it completes.
            for mode, chunk in graph.stream(inputs, config, stream_mode=["tasks", "updates"]):
                if mode == "tasks":
                    if "result" not in chunk:
                        # Checked only as a node is about to start: a node that already finished,
                        # the last one included, keeps its output.
                        if time.monotonic() - started > RUN_DEADLINE_SECONDS:
                            logger.warning("Research run stopped: exceeded its %ss deadline", RUN_DEADLINE_SECONDS)
                            return format_sse(EVENT_ERROR, {"message": RUN_TIMEOUT_MESSAGE})
                        emit(format_sse(EVENT_STAGE_STARTED, {"node": chunk["name"]}))
                else:
                    for node, node_update in chunk.items():
                        run_values.update(node_update or {})
                        emit(format_sse(EVENT_STAGE, summarize_stage(node, node_update)))
                # Checked before pulling the next chunk, since pulling is what runs the next node.
                # Leaving the loop closes the stream generator, so no further node starts.
                if cancelled.is_set():
                    logger.info("Research run cancelled: client disconnected")
                    return None
            active_provider = get_active_provider()[0]
        elapsed_ms = int((time.monotonic() - started) * 1000)
        return format_sse(EVENT_RESULT, build_result(run_values, active_provider, elapsed_ms))
    except Exception:
        # This thread is the request's top-level boundary: the full trace goes to the
        # server log and the client receives a generic message without internals.
        logger.exception("Research pipeline failed")
        return format_sse(EVENT_ERROR, {"message": PIPELINE_FAILURE_MESSAGE})


def _start_research(
    graph: Any,
    request: ResearchRequest,
    on_finish: Callable[[], None],
    started: Optional[float] = None,
) -> "_RunStream":
    """Starts the run now and returns the stream of its SSE chunks.

    Starting here, not when the response body is first read, guarantees `on_finish` runs
    even if the client disconnects before streaming begins.
    """
    loop = asyncio.get_running_loop()
    chunks: "asyncio.Queue[Optional[str]]" = asyncio.Queue()
    cancelled = threading.Event()

    def emit(chunk: Optional[str]) -> None:
        try:
            loop.call_soon_threadsafe(chunks.put_nowait, chunk)
        except RuntimeError:
            logger.warning("Research event dropped: the event loop closed before the run finished")

    def worker() -> None:
        final_chunk: Optional[str] = None
        try:
            final_chunk = _run_research(
                graph, str(request.thread_id), request.query, request.provider, emit, cancelled, started
            )
        finally:
            try:
                # Released before the final chunk, so a client that sends its next turn the
                # moment the result arrives never finds this run still holding its thread.
                on_finish()
            finally:
                if final_chunk is not None:
                    emit(final_chunk)
                emit(None)

    # A dedicated thread (not the request's threadpool) keeps the provider override
    # in one context for the whole synchronous graph run.
    threading.Thread(target=worker, name="research-pipeline", daemon=True).start()
    return _RunStream(chunks, cancelled)


class _RunStream:
    """Async iterator over one run's SSE chunks that owns the run's cancellation.

    Closing it, whether the run ended, the client left, or it was never read, tells the
    worker to stop before the next node. An async generator cannot do this: closing one
    that never started skips its body, `finally` included.
    """

    def __init__(self, chunks: "asyncio.Queue[Optional[str]]", cancelled: threading.Event) -> None:
        self._chunks = chunks
        self._cancelled = cancelled

    def __aiter__(self) -> "_RunStream":
        return self

    async def __anext__(self) -> str:
        try:
            chunk = await asyncio.wait_for(self._chunks.get(), timeout=SSE_HEARTBEAT_SECONDS)
        except asyncio.TimeoutError:
            return SSE_HEARTBEAT
        if chunk is None:
            await self.aclose()
            raise StopAsyncIteration
        return chunk

    async def aclose(self) -> None:
        self._cancelled.set()


class _RunStreamResponse(StreamingResponse):
    """Streams the run and cancels it as soon as the client disconnects.

    It always listens for the disconnect while streaming. From ASGI spec 2.4 Starlette only
    notices one when a send fails, which can be a whole node later. Starlette also never
    closes the body iterator on disconnect, so the stream is closed here however the
    response ends.
    """

    def __init__(self, stream: _RunStream) -> None:
        super().__init__(stream, media_type="text/event-stream", headers=SSE_HEADERS)
        self._run_stream = stream

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        try:
            async with anyio.create_task_group() as task_group:

                async def stream_until_done() -> None:
                    try:
                        await self.stream_response(send)
                    except OSError:
                        logger.info("Research stream ended: client disconnected")  # spec 2.4 send failure
                    task_group.cancel_scope.cancel()

                async def stop_on_disconnect() -> None:
                    await self.listen_for_disconnect(receive)
                    task_group.cancel_scope.cancel()

                task_group.start_soon(stream_until_done)
                task_group.start_soon(stop_on_disconnect)
        finally:
            await self._run_stream.aclose()


def create_api(
    graph_factory: Callable[[], Any] = create_research_graph,
    rate_limiter_factory: Callable[[], RateLimiter] = create_rate_limiter,
) -> FastAPI:
    api = FastAPI(title="ResearchFlow AI", docs_url=None, redoc_url=None, openapi_url=None)

    # One compiled graph per process: its checkpointer holds conversation state (ADR-007).
    graph_lock = threading.Lock()
    graph_holder: dict = {}

    # Threads with a run in flight. Overlapping runs on one thread would fork its checkpoints;
    # this guard is per process (see ADR-007 for the cross-instance trade-off).
    active_threads: set = set()
    active_threads_lock = threading.Lock()

    run_slots = threading.BoundedSemaphore(MAX_CONCURRENT_RUNS)

    def finish_run(thread_id: str) -> None:
        with active_threads_lock:
            active_threads.discard(thread_id)
        run_slots.release()

    def get_graph() -> Any:
        with graph_lock:
            if "graph" not in graph_holder:
                graph_holder["graph"] = graph_factory()
            return graph_holder["graph"]

    # Built after the graph, so on Postgres it reuses the pool the checkpointer opened.
    limiter_lock = threading.Lock()
    limiter_holder: dict = {}

    def get_rate_limiter() -> RateLimiter:
        with limiter_lock:
            if "limiter" not in limiter_holder:
                limiter_holder["limiter"] = rate_limiter_factory()
            return limiter_holder["limiter"]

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
    async def research(request: ResearchRequest, http_request: Request) -> _RunStreamResponse:
        # The run deadline counts from here, so the work before the pipeline starts is in budget.
        started = time.monotonic()
        if request.provider is not None and request.provider not in get_configured_providers():
            raise HTTPException(status_code=400, detail=PROVIDER_NOT_CONFIGURED_MESSAGE)
        thread_id = str(request.thread_id)
        with active_threads_lock:
            if thread_id in active_threads:
                raise HTTPException(status_code=409, detail=THREAD_BUSY_MESSAGE)
            if not run_slots.acquire(blocking=False):
                raise HTTPException(status_code=429, detail=AT_CAPACITY_MESSAGE)
            active_threads.add(thread_id)
        try:
            graph = await run_in_threadpool(get_graph)
            # Counted last, so a request refused for any other reason spends no allowance (ADR-010).
            limiter = await run_in_threadpool(get_rate_limiter)
            decision = await run_in_threadpool(limiter.check, client_address(http_request))
        except (CheckpointerUnavailableError, RateLimitUnavailableError) as exc:
            finish_run(thread_id)
            # Specifics go to the server log only; nothing is cached, so the next request retries.
            # A limiter outage refuses the run rather than letting it through unmetered.
            logger.error("Research unavailable: %s", exc)
            raise HTTPException(status_code=503, detail=STORAGE_UNAVAILABLE_MESSAGE) from None
        except BaseException:
            finish_run(thread_id)
            raise
        if not decision.allowed:
            finish_run(thread_id)
            logger.info("Research rate limited (%s limit)", decision.scope)
            template = GLOBAL_RATE_LIMITED_MESSAGE if decision.scope == SCOPE_GLOBAL else CLIENT_RATE_LIMITED_MESSAGE
            raise HTTPException(
                status_code=429,
                detail=template.format(wait=_format_wait(decision.retry_after_seconds)),
                headers={"Retry-After": str(decision.retry_after_seconds)},
            )
        # Once started, the worker releases the thread and its slot when the run ends, even
        # after a disconnect; if it cannot start, nothing else will, so release here.
        try:
            events = _start_research(graph, request, on_finish=lambda: finish_run(thread_id), started=started)
        except BaseException:
            finish_run(thread_id)
            raise
        return _RunStreamResponse(events)

    return api
