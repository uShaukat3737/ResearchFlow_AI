"""HTTP API used by the web UI (app/server)."""
import pytest
from fastapi.testclient import TestClient

from app.server.api import create_api
from app.utils import llm_router

KEY_ENV_VARS = (
    "OPENAI_API_KEY", "ANTHROPIC_API_KEY", "GEMINI_API_KEY", "GROQ_API_KEY", "TAVILY_API_KEY", "LLM_PROVIDER",
    "DATABASE_URL", "VERCEL",
)


@pytest.fixture(autouse=True)
def _offline(monkeypatch):
    """Run every API test in mock mode unless a test configures keys itself."""
    for name in KEY_ENV_VARS:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(llm_router, "_ollama_available", lambda: False)


@pytest.fixture
def client():
    with TestClient(create_api()) as test_client:
        yield test_client


def test_providers_endpoint_lists_configured_providers_with_default(monkeypatch, client):
    monkeypatch.setenv("GROQ_API_KEY", "gsk-real")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-real")

    response = client.get("/api/providers")

    assert response.status_code == 200
    body = response.json()
    assert [p["id"] for p in body["providers"]] == ["anthropic", "groq"]
    assert all(p["label"] for p in body["providers"])
    assert body["default"] == "anthropic"
    assert "sk-ant-real" not in response.text, "API keys must never be returned"


def test_sessions_endpoint_issues_distinct_uuid4_thread_ids(client):
    import uuid

    first = client.post("/api/sessions")
    second = client.post("/api/sessions")

    assert first.status_code == second.status_code == 201
    ids = [first.json()["thread_id"], second.json()["thread_id"]]
    assert all(uuid.UUID(i).version == 4 for i in ids)
    assert ids[0] != ids[1]


def _read_events(response):
    """Parse a text/event-stream body into (event, data) pairs."""
    import json

    events = []
    for block in response.text.replace("\r\n", "\n").split("\n\n"):
        fields = dict(line.split(": ", 1) for line in block.splitlines() if ": " in line)
        if "event" in fields:
            events.append((fields["event"], json.loads(fields["data"])))
    return events


def _new_thread(client):
    return client.post("/api/sessions").json()["thread_id"]


def test_research_streams_stage_events_then_report(client):
    response = client.post(
        "/api/research",
        json={"thread_id": _new_thread(client), "query": "Provide an earnings report on Microsoft"},
    )

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    events = _read_events(response)
    stages = [data["node"] for name, data in events if name == "stage"]
    assert stages == ["clarity_agent", "research_agent", "synthesis_agent"], "high confidence skips the validator"
    research = next(data for name, data in events if name == "stage" and data["node"] == "research_agent")
    assert research["details"]["confidence_score"] == 8
    assert research["details"]["attempts"] == 1

    name, result = events[-1]
    assert name == "result"
    assert result["kind"] == "report"
    assert "Microsoft" in result["message"]
    assert result["sources"] and all(s["url"].startswith("https://") for s in result["sources"])
    assert result["provider"] is None, "no configured provider means offline mock data"
    assert isinstance(result["elapsed_ms"], int)


def test_clarification_answer_resumes_the_same_thread(client):
    thread_id = _new_thread(client)

    first = _read_events(client.post("/api/research", json={"thread_id": thread_id, "query": "What are their latest numbers?"}))
    assert first[-1][0] == "result"
    assert first[-1][1]["kind"] == "clarification"
    assert first[-1][1]["message"], "the clarifying question must be shown to the user"
    assert [data["node"] for name, data in first if name == "stage"] == ["clarity_agent"]

    second = _read_events(client.post("/api/research", json={"thread_id": thread_id, "query": "Microsoft"}))
    assert second[-1][1]["kind"] == "report"
    assert "Microsoft" in second[-1][1]["message"]


class _RecordingGraph:
    """Stands in for the compiled graph to observe what an agent would see mid-run."""

    def __init__(self, fail=False):
        self.fail = fail
        self.provider_seen_by_node = None

    def get_state(self, config):
        from types import SimpleNamespace
        return SimpleNamespace(values={})

    def stream(self, inputs, config, stream_mode):
        self.provider_seen_by_node = llm_router.get_active_provider()[0]
        if self.fail:
            raise KeyError("internal detail that must not reach the client")
        yield "tasks", {"id": "t1", "name": "clarity_agent", "input": {}, "triggers": ()}
        yield "updates", {"clarity_agent": {"clarity_status": "clear"}}


def test_requested_provider_applies_to_agents_inside_the_pipeline(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-real-openai")
    monkeypatch.setenv("GROQ_API_KEY", "gsk-real")
    graph = _RecordingGraph()

    with TestClient(create_api(graph_factory=lambda: graph)) as test_client:
        events = _read_events(test_client.post(
            "/api/research", json={"thread_id": _new_thread(test_client), "query": "Groq please", "provider": "groq"}
        ))

    assert graph.provider_seen_by_node == "groq"
    assert events[-1][1]["provider"] == "groq"
    assert llm_router.get_active_provider()[0] == "openai", "the override must not leak outside the request"


def test_pipeline_failure_streams_generic_error_event(monkeypatch):
    graph = _RecordingGraph(fail=True)

    with TestClient(create_api(graph_factory=lambda: graph)) as test_client:
        response = test_client.post("/api/research", json={"thread_id": _new_thread(test_client), "query": "Apple"})

    events = _read_events(response)
    assert events[-1][0] == "error"
    assert "internal detail" not in response.text
    assert "Traceback" not in response.text


@pytest.mark.parametrize(
    "payload, status",
    [
        ({"query": "Apple", "provider": "anthropic"}, 400),  # not configured in this environment
        ({"query": "Apple", "thread_id": "../../etc"}, 422),
        ({"query": "Apple", "thread_id": "00000000-0000-0000-0000-000000000000"}, 422),
        ({"query": "Apple", "thread_id": "a8098c1a-f86e-11da-bd1a-00112444be1e"}, 422),  # uuid1: predictable
        ({"query": "   "}, 422),
        ({"query": "x" * 4001}, 422),
    ],
    ids=["unconfigured-provider", "non-uuid-thread", "nil-uuid-thread", "uuid1-thread", "blank-query", "oversized-query"],
)
def test_research_rejects_invalid_requests(client, payload, status):
    body = {"thread_id": _new_thread(client), **payload}

    response = client.post("/api/research", json=body)

    assert response.status_code == status
    assert response.headers["content-type"].startswith("application/json")
    assert "anthropic" not in response.text, "client input must not be reflected in errors"


def test_research_returns_503_while_checkpoint_database_is_unavailable_and_retries():
    from app.memory.checkpoint import CheckpointerUnavailableError

    attempts = []
    graph = _RecordingGraph()

    def flaky_factory():
        attempts.append(1)
        if len(attempts) == 1:
            raise CheckpointerUnavailableError("Could not connect to the checkpoint database (PoolTimeout).")
        return graph

    with TestClient(create_api(graph_factory=flaky_factory)) as test_client:
        thread_id = _new_thread(test_client)
        down = test_client.post("/api/research", json={"thread_id": thread_id, "query": "Apple"})
        up = test_client.post("/api/research", json={"thread_id": thread_id, "query": "Apple"})

    assert down.status_code == 503
    detail = down.json()["detail"]
    assert "PoolTimeout" not in detail and "DATABASE_URL" not in detail, "do not reveal deployment configuration"
    assert up.status_code == 200, "a later request must retry building the graph"


def test_vercel_entrypoint_exposes_the_api_as_app(monkeypatch):
    """Vercel's Python runtime serves the module-level `app` of api/index.py."""
    import importlib.util
    import os

    # A developer's .env must not leak real keys into the rest of the offline suite.
    monkeypatch.setattr("dotenv.load_dotenv", lambda *args, **kwargs: False)

    path = os.path.join(os.path.dirname(__file__), "..", "api", "index.py")
    spec = importlib.util.spec_from_file_location("vercel_api_index", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    with TestClient(module.app) as test_client:
        assert test_client.get("/api/providers").status_code == 200


def test_research_announces_each_stage_before_it_completes(client):
    events = _read_events(client.post(
        "/api/research", json={"thread_id": _new_thread(client), "query": "Tell me about Acme Corp revenue"}
    ))

    trace = [(name, data["node"]) for name, data in events if name in ("stage_started", "stage")]
    # Low mock confidence for an unknown company: research and validation loop until sufficient.
    assert trace == [
        ("stage_started", "clarity_agent"), ("stage", "clarity_agent"),
        ("stage_started", "research_agent"), ("stage", "research_agent"),
        ("stage_started", "validator_agent"), ("stage", "validator_agent"),
        ("stage_started", "research_agent"), ("stage", "research_agent"),
        ("stage_started", "validator_agent"), ("stage", "validator_agent"),
        ("stage_started", "synthesis_agent"), ("stage", "synthesis_agent"),
    ]


def test_result_sources_drop_non_http_urls():
    from app.server.events import summarize_sources

    sources = summarize_sources([
        {"title": "Fine", "url": "https://example.com/a", "content": "ok"},
        {"title": "Evil", "url": "javascript:alert(1)", "content": "x"},
    ])

    assert [s["url"] for s in sources] == ["https://example.com/a", ""]


class _BlockingGraph(_RecordingGraph):
    """Holds its run open until released, to overlap two requests deterministically."""

    def __init__(self):
        super().__init__()
        import threading
        self.started = threading.Event()
        self.release = threading.Event()

    def stream(self, inputs, config, stream_mode):
        if not self.started.is_set():  # only the first run blocks
            self.started.set()
            assert self.release.wait(timeout=10), "test never released the run"
        yield "updates", {"clarity_agent": {"clarity_status": "clear"}}


def test_second_request_on_a_running_thread_is_rejected_with_409():
    import threading

    graph = _BlockingGraph()
    with TestClient(create_api(graph_factory=lambda: graph)) as test_client:
        thread_id = _new_thread(test_client)
        body = {"thread_id": thread_id, "query": "Apple"}
        first = {}
        runner = threading.Thread(target=lambda: first.setdefault("response", test_client.post("/api/research", json=body)))
        runner.start()
        assert graph.started.wait(timeout=10)

        overlapping = test_client.post("/api/research", json=body)
        other_thread = test_client.post("/api/research", json={**body, "thread_id": _new_thread(test_client)})

        graph.release.set()
        runner.join(timeout=10)
        after = test_client.post("/api/research", json=body)

    assert overlapping.status_code == 409
    assert first["response"].status_code == 200
    assert other_thread.status_code == 200, "other conversations are not blocked"
    assert after.status_code == 200, "the thread is released when its run ends"


class _ForeignCheckpointGraph(_RecordingGraph):
    """Its checkpoint holds another run's report: the result must come from this run's own updates."""

    def get_state(self, config):
        from types import SimpleNamespace
        from langchain_core.messages import AIMessage
        return SimpleNamespace(values={"clarity_status": "clear", "messages": [AIMessage("FOREIGN REPORT")]})

    def stream(self, inputs, config, stream_mode):
        from langchain_core.messages import AIMessage
        yield "updates", {"clarity_agent": {"clarity_status": "clear"}}
        yield "updates", {"research_agent": {"confidence_score": 7, "attempts": 1, "research_data": [
            {"title": "Own", "url": "https://own.example.com", "content": "own data"}]}}
        yield "updates", {"synthesis_agent": {"messages": [AIMessage("OWN REPORT")]}}


def test_result_is_built_from_the_runs_own_updates():
    with TestClient(create_api(graph_factory=_ForeignCheckpointGraph)) as test_client:
        events = _read_events(test_client.post(
            "/api/research", json={"thread_id": _new_thread(test_client), "query": "Apple"}
        ))

    name, result = events[-1]
    assert name == "result"
    assert result["message"] == "OWN REPORT"
    assert result["confidence_score"] == 7
    assert [s["url"] for s in result["sources"]] == ["https://own.example.com"]


class _ThreeNodeGraph(_RecordingGraph):
    def __init__(self):
        super().__init__()
        self.nodes_run = []

    def stream(self, inputs, config, stream_mode):
        for node in ("clarity_agent", "research_agent", "synthesis_agent"):
            self.nodes_run.append(node)
            yield "updates", {node: {}}


def test_cancelled_run_stops_before_the_next_node():
    """A disconnected client must not keep spending LLM and search quota."""
    import threading

    from app.server.api import _run_research

    graph = _ThreeNodeGraph()
    cancelled = threading.Event()
    emitted = []

    def emit(chunk):
        emitted.append(chunk)
        cancelled.set()  # the client goes away right after the first event

    final_chunk = _run_research(graph, "4f0c4e8e-0f0a-4c3e-9f7d-1f2b3c4d5e6f", "Apple", None, emit, cancelled)

    assert graph.nodes_run == ["clarity_agent"]
    assert final_chunk is None, "no result for an abandoned run"
    assert not any("event: result" in chunk for chunk in emitted)


def test_run_after_a_cancelled_run_restarts_cleanly_on_the_same_thread():
    """A cancelled run leaves a pending node in the checkpoint; the next input must start from clarity."""
    import threading

    from app.graph.builder import create_research_graph
    from app.server.api import _run_research

    graph = create_research_graph()
    thread_id = "4f0c4e8e-0f0a-4c3e-9f7d-1f2b3c4d5e6f"
    cancelled = threading.Event()

    def cancel_after_clarity(chunk):
        if chunk.startswith("event: stage\n") and '"clarity_agent"' in chunk:
            cancelled.set()

    _run_research(graph, thread_id, "Provide an earnings report on Microsoft", None, cancel_after_clarity, cancelled)
    chunks = []
    final_chunk = _run_research(
        graph, thread_id, "Provide an earnings report on Apple", None, chunks.append, threading.Event()
    )

    started = [c.split('"node": "')[1].split('"')[0] for c in chunks if c.startswith("event: stage_started")]
    assert started == ["clarity_agent", "research_agent", "synthesis_agent"]
    assert final_chunk.startswith("event: result") and "Apple" in final_chunk


def test_runs_beyond_the_per_instance_cap_are_rejected_with_429(monkeypatch):
    import threading

    import app.server.api as api_module

    monkeypatch.setattr(api_module, "MAX_CONCURRENT_RUNS", 1)
    graph = _BlockingGraph()
    with TestClient(create_api(graph_factory=lambda: graph)) as test_client:
        first_body = {"thread_id": _new_thread(test_client), "query": "Apple"}
        runner = threading.Thread(target=lambda: test_client.post("/api/research", json=first_body))
        runner.start()
        assert graph.started.wait(timeout=10)

        over_cap = test_client.post("/api/research", json={"thread_id": _new_thread(test_client), "query": "Apple"})

        graph.release.set()
        runner.join(timeout=10)
        after = test_client.post("/api/research", json={"thread_id": _new_thread(test_client), "query": "Apple"})

    assert over_cap.status_code == 429
    assert after.status_code == 200, "capacity is returned when a run ends"


def test_failure_to_start_the_run_releases_the_thread_and_its_slot(monkeypatch):
    import threading

    import app.server.api as api_module

    monkeypatch.setattr(api_module, "MAX_CONCURRENT_RUNS", 1)
    real_start = threading.Thread.start

    def refuse_pipeline_thread(self):
        if self.name == "research-pipeline":
            raise RuntimeError("can't start new thread")
        real_start(self)

    with TestClient(create_api(), raise_server_exceptions=False) as test_client:
        body = {"thread_id": _new_thread(test_client), "query": "Provide an earnings report on Microsoft"}
        monkeypatch.setattr(threading.Thread, "start", refuse_pipeline_thread)
        failed = test_client.post("/api/research", json=body)
        monkeypatch.setattr(threading.Thread, "start", real_start)
        retry = test_client.post("/api/research", json=body)

    assert failed.status_code == 500
    assert retry.status_code == 200, "a run that never started must not hold its thread or capacity slot"


class _GatedThreeNodeGraph(_ThreeNodeGraph):
    """Holds its first node until released, so the client can leave before streaming begins."""

    def __init__(self):
        import threading

        super().__init__()
        self.started = threading.Event()
        self.release = threading.Event()

    def stream(self, inputs, config, stream_mode):
        for node in ("clarity_agent", "research_agent", "synthesis_agent"):
            self.nodes_run.append(node)
            if node == "clarity_agent":
                self.started.set()
                assert self.release.wait(timeout=10), "test never released the run"
            yield "updates", {node: {}}


def test_closing_the_stream_before_reading_it_cancels_the_run():
    """Starlette closes the body without iterating it when the client disconnects early."""
    import asyncio
    import threading
    import uuid

    from app.server.api import ResearchRequest, _start_research

    graph = _GatedThreeNodeGraph()
    finished = threading.Event()

    async def disconnect_before_streaming():
        request = ResearchRequest(thread_id=uuid.uuid4(), query="Apple")
        stream = _start_research(graph, request, on_finish=finished.set)
        assert await asyncio.to_thread(graph.started.wait, 10)
        await stream.aclose()

    asyncio.run(disconnect_before_streaming())
    graph.release.set()

    assert finished.wait(timeout=10), "the run must still release its thread and slot"
    assert graph.nodes_run == ["clarity_agent"], "no further node runs for a client that left"


def test_untitled_source_keeps_a_visible_title():
    from app.server.events import summarize_sources

    sources = summarize_sources([
        {"title": "", "url": "javascript:alert(1)", "content": "x"},
        {"url": "https://untitled.example.com", "content": "y"},
    ])

    assert [s["url"] for s in sources] == ["", "https://untitled.example.com"]
    assert sources[0]["title"] == "Untitled source", "an unsafe URL must not be echoed back as the title"
    assert sources[1]["title"] == "https://untitled.example.com"


class _SlowThreeNodeGraph(_ThreeNodeGraph):
    def stream(self, inputs, config, stream_mode):
        import time

        for node in ("clarity_agent", "research_agent", "synthesis_agent"):
            yield "tasks", {"name": node}  # the real stream announces each node before running it
            self.nodes_run.append(node)
            time.sleep(0.05)
            yield "updates", {node: {}}


def test_run_past_its_deadline_stops_before_the_next_node_with_a_timeout_error(monkeypatch):
    """The run must end inside the serverless function limit, with a message the user can act on."""
    import app.server.api as api_module

    monkeypatch.setattr(api_module, "RUN_DEADLINE_SECONDS", 0.01)
    graph = _SlowThreeNodeGraph()
    with TestClient(create_api(graph_factory=lambda: graph)) as test_client:
        events = _read_events(test_client.post(
            "/api/research", json={"thread_id": _new_thread(test_client), "query": "Apple"}
        ))

    assert graph.nodes_run == ["clarity_agent"]
    assert events[-1] == ("error", {"message": api_module.RUN_TIMEOUT_MESSAGE})


def test_result_reports_whether_the_run_used_mock_data(client):
    """ADR-009: the UI must be able to tell a live report from one built on fallback data."""
    with TestClient(create_api(graph_factory=_ForeignCheckpointGraph)) as live_client:
        live = _read_events(live_client.post(
            "/api/research", json={"thread_id": _new_thread(live_client), "query": "Apple"}
        ))[-1]
    offline = _read_events(client.post(
        "/api/research", json={"thread_id": _new_thread(client), "query": "Provide an earnings report on Microsoft"}
    ))[-1]

    assert live[0] == offline[0] == "result"
    assert live[1]["used_mock"] is False
    assert offline[1]["used_mock"] is True, "no keys are configured, so every agent used its fallback"


def test_result_is_sent_only_after_the_run_releases_its_capacity(monkeypatch):
    """A client that sends its next turn the instant a result arrives must not be turned away."""
    import threading
    import time

    import app.server.api as api_module

    class _SlowReleaseSemaphore(threading.BoundedSemaphore):
        def release(self, n=1):
            time.sleep(0.5)  # widens the window between the result event and the release
            super().release(n)

    monkeypatch.setattr(api_module, "MAX_CONCURRENT_RUNS", 1)
    monkeypatch.setattr(threading, "BoundedSemaphore", _SlowReleaseSemaphore)
    with TestClient(create_api()) as test_client:
        thread_id = _new_thread(test_client)
        query = {"thread_id": thread_id, "query": "Provide an earnings report on Microsoft"}
        with test_client.stream("POST", "/api/research", json=query) as first:
            for line in first.iter_lines():
                if line == "event: result":
                    break
            follow_up = test_client.post("/api/research", json={**query, "query": "And Apple?"})

    assert follow_up.status_code == 200


class _ObservedGatedGraph(_GatedThreeNodeGraph):
    """Also signals when its stream is finished or closed, i.e. when the run is over."""

    def __init__(self):
        import threading

        super().__init__()
        self.done = threading.Event()

    def stream(self, inputs, config, stream_mode):
        try:
            yield from super().stream(inputs, config, stream_mode)
        finally:
            self.done.set()


def test_real_client_disconnect_stops_the_run_before_the_next_node(monkeypatch):
    """End to end through uvicorn: a browser that closes the page mid-node stops the pipeline."""
    import json
    import socket
    import threading
    import time
    import uuid

    import uvicorn

    import app.server.api as api_module

    stream_closed = threading.Event()
    real_aclose = api_module._RunStream.aclose

    async def observed_aclose(self):
        await real_aclose(self)
        stream_closed.set()

    monkeypatch.setattr(api_module._RunStream, "aclose", observed_aclose)
    graph = _ObservedGatedGraph()
    server = uvicorn.Server(uvicorn.Config(
        create_api(graph_factory=lambda: graph), host="127.0.0.1", port=0, log_level="warning",
    ))
    server_thread = threading.Thread(target=server.run, daemon=True)
    server_thread.start()
    try:
        deadline = time.monotonic() + 10
        while not server.started:
            assert time.monotonic() < deadline, "uvicorn did not start"
            time.sleep(0.01)
        port = server.servers[0].sockets[0].getsockname()[1]

        body = json.dumps({"thread_id": str(uuid.uuid4()), "query": "Apple"}).encode()
        with socket.create_connection(("127.0.0.1", port), timeout=10) as client:
            client.sendall(
                b"POST /api/research HTTP/1.1\r\nHost: localhost\r\nContent-Type: application/json\r\n"
                + f"Content-Length: {len(body)}\r\n\r\n".encode() + body
            )
            assert graph.started.wait(timeout=10), "the run never started"
        # The client is gone: the node may only finish once the server has noticed and closed the stream.
        assert stream_closed.wait(timeout=10), "the server never noticed the disconnect"
        graph.release.set()

        assert graph.done.wait(timeout=10), "the run never ended"
        assert graph.nodes_run == ["clarity_agent"], "no further node runs for a client that left"
    finally:
        graph.release.set()
        server.should_exit = True
        server_thread.join(timeout=10)


def test_disconnect_is_detected_whatever_asgi_spec_the_server_reports():
    """From ASGI spec 2.4 Starlette stops listening for disconnects; the run must still stop."""
    import asyncio
    import uuid

    from app.server.api import ResearchRequest, _RunStreamResponse, _start_research

    graph = _ObservedGatedGraph()

    async def client_leaves_mid_node():
        disconnected = asyncio.Event()

        async def receive():
            await disconnected.wait()
            return {"type": "http.disconnect"}

        async def send(message):
            pass  # a 2.4 server may accept sends after a disconnect without raising

        stream = _start_research(graph, ResearchRequest(thread_id=uuid.uuid4(), query="Apple"), on_finish=lambda: None)
        scope = {"type": "http", "asgi": {"version": "3.0", "spec_version": "2.4"}}
        response_task = asyncio.create_task(_RunStreamResponse(stream)(scope, receive, send))
        assert await asyncio.to_thread(graph.started.wait, 10)
        disconnected.set()
        assert await asyncio.to_thread(stream._cancelled.wait, 10), "the disconnect was never noticed"
        graph.release.set()
        await asyncio.wait_for(response_task, timeout=10)

    asyncio.run(client_leaves_mid_node())

    assert graph.done.wait(timeout=10), "the run never ended"
    assert graph.nodes_run == ["clarity_agent"], "no further node runs for a client that left"


class _SlowFinalNodeGraph(_ThreeNodeGraph):
    """Announces each node like the real stream, and its last node runs past the deadline."""

    def stream(self, inputs, config, stream_mode):
        import time

        from langchain_core.messages import AIMessage

        for node in ("clarity_agent", "research_agent", "synthesis_agent"):
            yield "tasks", {"name": node}
            self.nodes_run.append(node)
            if node == "synthesis_agent":
                time.sleep(0.2)
                yield "updates", {node: {"messages": [AIMessage("FINISHED REPORT")]}}
            else:
                yield "updates", {node: {"clarity_status": "clear"} if node == "clarity_agent" else {}}


def test_run_that_finishes_its_last_node_past_the_deadline_still_returns_its_report(monkeypatch):
    """The deadline only stops new nodes; a finished report must never be discarded."""
    import app.server.api as api_module

    monkeypatch.setattr(api_module, "RUN_DEADLINE_SECONDS", 0.1)
    graph = _SlowFinalNodeGraph()
    with TestClient(create_api(graph_factory=lambda: graph)) as test_client:
        events = _read_events(test_client.post(
            "/api/research", json={"thread_id": _new_thread(test_client), "query": "Apple"}
        ))

    name, result = events[-1]
    assert name == "result"
    assert result["message"] == "FINISHED REPORT"


def test_worst_case_run_fits_inside_the_vercel_function_limit():
    """The deadline stops new nodes; the slowest node must still finish before Vercel kills the function.

    Provider SDKs sleep for a server's Retry-After (up to 60s) before a retry, which no per-call
    timeout bounds, so the budget only holds if hosted clients do not retry.
    """
    import json
    from pathlib import Path

    import app.server.api as api_module
    from app.tools.tavily_search import TAVILY_TIMEOUT_SECONDS
    from app.utils import llm_router

    vercel = json.loads((Path(__file__).resolve().parents[1] / "vercel.json").read_text())
    max_duration = vercel["functions"]["api/index.py"]["maxDuration"]
    call = llm_router.LLM_REQUEST_TIMEOUT_SECONDS
    # research: condensation + query formulation + evaluation, plus one search;
    # synthesis: condensation + the report.
    slowest_node = max(3 * call + TAVILY_TIMEOUT_SECONDS, call + llm_router.SYNTHESIS_REQUEST_TIMEOUT_SECONDS)

    assert llm_router.LLM_MAX_RETRIES == 0, "SDK retries can sleep for Retry-After, outside any timeout"
    assert api_module.RUN_DEADLINE_SECONDS + slowest_node < max_duration


@pytest.mark.parametrize("spec_version", ["2.3", "2.4"])
def test_failed_send_ends_the_response_quietly_and_cancels_the_run(spec_version):
    """A server that raises on send after a disconnect must not crash the response or keep the run going."""
    import asyncio
    import uuid

    from app.server.api import ResearchRequest, _RunStreamResponse, _start_research

    graph = _ObservedGatedGraph()

    async def client_gone():
        async def receive():
            await asyncio.Event().wait()  # the server never reports the disconnect itself

        async def send(message):
            if message["type"] == "http.response.body":
                raise OSError("connection reset by peer")

        stream = _start_research(graph, ResearchRequest(thread_id=uuid.uuid4(), query="Apple"), on_finish=lambda: None)
        scope = {"type": "http", "asgi": {"version": "3.0", "spec_version": spec_version}}
        await asyncio.wait_for(_RunStreamResponse(stream)(scope, receive, send), timeout=10)
        return stream

    graph.release.set()  # the first node completes and its event hits the failing send
    stream = asyncio.run(client_gone())

    assert stream._cancelled.is_set()
    assert graph.done.wait(timeout=10)


def _limited_api(per_client=1, per_day=0, graph_factory=None):
    from app.server.rate_limit import DAY_SECONDS, HOUR_SECONDS, MemoryRateLimitStore, RateLimiter, RateLimitRule

    def limiter_factory():
        return RateLimiter(MemoryRateLimitStore(), RateLimitRule(per_client, HOUR_SECONDS), RateLimitRule(per_day, DAY_SECONDS))

    return create_api(graph_factory=graph_factory or (lambda: _RecordingGraph()), rate_limiter_factory=limiter_factory)


def _research(test_client):
    return test_client.post("/api/research", json={"thread_id": _new_thread(test_client), "query": "Apple"})


def test_research_over_the_client_limit_is_rejected_with_429_and_retry_after():
    api = _limited_api(per_client=1)
    with TestClient(api, client=("203.0.113.7", 50000)) as first_client, \
            TestClient(api, client=("198.51.100.4", 50000)) as other_client:
        allowed = _research(first_client)
        limited = _research(first_client)
        other = _research(other_client)

    assert allowed.status_code == 200
    assert limited.status_code == 429
    assert 0 < int(limited.headers["Retry-After"]) <= 3600
    assert "too many" in limited.json()["detail"].lower()
    assert other.status_code == 200, "other clients keep their own allowance"


def test_research_over_the_global_limit_is_rejected_with_429():
    api = _limited_api(per_client=0, per_day=1)
    with TestClient(api, client=("203.0.113.7", 50000)) as first_client, \
            TestClient(api, client=("198.51.100.4", 50000)) as other_client:
        assert _research(first_client).status_code == 200
        limited = _research(other_client)

    assert limited.status_code == 429
    assert "today" in limited.json()["detail"].lower()


def test_rate_limit_is_read_from_the_environment_by_default(monkeypatch):
    monkeypatch.setenv("RESEARCH_LIMIT_PER_CLIENT_PER_HOUR", "1")
    with TestClient(create_api(graph_factory=lambda: _RecordingGraph())) as test_client:
        assert _research(test_client).status_code == 200
        assert _research(test_client).status_code == 429


def test_forwarded_ip_headers_are_ignored_outside_vercel():
    """Locally there is no trusted proxy: a client could otherwise pick a fresh address per request."""
    with TestClient(_limited_api(per_client=1)) as test_client:
        first = test_client.post("/api/research", headers={"X-Forwarded-For": "1.1.1.1"},
                                 json={"thread_id": _new_thread(test_client), "query": "Apple"})
        second = test_client.post("/api/research", headers={"X-Forwarded-For": "2.2.2.2"},
                                  json={"thread_id": _new_thread(test_client), "query": "Apple"})

    assert first.status_code == 200
    assert second.status_code == 429


@pytest.mark.parametrize("headers, expected", [
    ({"x-vercel-forwarded-for": "203.0.113.7", "x-forwarded-for": "198.51.100.1"}, "203.0.113.7"),
    ({"x-vercel-forwarded-for": "unknown", "x-real-ip": "203.0.113.5"}, "203.0.113.5"),
    ({"x-forwarded-for": " , 203.0.113.6"}, "10.1.2.3"),
    ({"x-real-ip": "203.0.113.8"}, "203.0.113.8"),
    ({"x-forwarded-for": "203.0.113.9, 10.0.0.1"}, "203.0.113.9"),
    ({}, "10.1.2.3"),
])
def test_client_address_on_vercel_uses_the_platform_headers(monkeypatch, headers, expected):
    from starlette.requests import Request

    from app.server.api import client_address

    monkeypatch.setenv("VERCEL", "1")
    scope = {
        "type": "http", "client": ("10.1.2.3", 1234),
        "headers": [(k.encode("latin-1"), v.encode("latin-1")) for k, v in headers.items()],
    }

    assert client_address(Request(scope)) == expected


def test_requests_that_never_start_do_not_spend_the_rate_limit():
    from app.memory.checkpoint import CheckpointerUnavailableError

    attempts = []

    def flaky_factory():
        attempts.append(1)
        if len(attempts) == 1:
            raise CheckpointerUnavailableError("Could not connect to the checkpoint database (PoolTimeout).")
        return _RecordingGraph()

    with TestClient(_limited_api(per_client=1, graph_factory=flaky_factory)) as test_client:
        thread_id = _new_thread(test_client)
        down = test_client.post("/api/research", json={"thread_id": thread_id, "query": "Apple"})
        up = test_client.post("/api/research", json={"thread_id": thread_id, "query": "Apple"})

    assert down.status_code == 503
    assert up.status_code == 200, "the failed request must not count against the client's allowance"


def test_rate_limiter_outage_fails_closed_with_503_and_releases_the_slot(monkeypatch):
    import app.server.api as api_module
    from app.server.rate_limit import RateLimitUnavailableError

    monkeypatch.setattr(api_module, "MAX_CONCURRENT_RUNS", 1)

    class _DownLimiter:
        calls = 0

        def check(self, client_id):
            _DownLimiter.calls += 1
            if _DownLimiter.calls == 1:
                raise RateLimitUnavailableError("Rate limit storage unavailable (OperationalError).")
            from app.server.rate_limit import RateLimitDecision
            return RateLimitDecision(allowed=True)

    api = create_api(graph_factory=lambda: _RecordingGraph(), rate_limiter_factory=_DownLimiter)
    with TestClient(api) as test_client:
        down = _research(test_client)
        up = _research(test_client)

    assert down.status_code == 503
    assert "OperationalError" not in down.json()["detail"]
    assert up.status_code == 200, "the failed check must release the run's capacity slot"


def test_run_deadline_counts_from_request_arrival_not_from_the_run_start(monkeypatch):
    """Graph build and rate limit checks run before the pipeline; they must spend the same budget."""
    import time

    import app.server.api as api_module
    from app.server.rate_limit import RateLimitDecision

    monkeypatch.setattr(api_module, "RUN_DEADLINE_SECONDS", 0.2)

    class _SlowLimiter:
        def check(self, client_id):
            time.sleep(0.3)
            return RateLimitDecision(allowed=True)

    api = create_api(graph_factory=lambda: _RecordingGraph(), rate_limiter_factory=_SlowLimiter)
    with TestClient(api) as test_client:
        events = _read_events(_research(test_client))

    assert [name for name, _ in events] == ["error"], "no node may start once the deadline has passed"
    assert events[0][1]["message"] == api_module.RUN_TIMEOUT_MESSAGE


def test_rejected_requests_do_not_spend_the_rate_limit():
    """409 (busy thread) and 400 (unconfigured provider) are refused before the limiter counts."""
    import threading

    graph = _BlockingGraph()
    with TestClient(_limited_api(per_client=2, graph_factory=lambda: graph)) as test_client:
        body = {"thread_id": _new_thread(test_client), "query": "Apple"}
        runner = threading.Thread(target=lambda: test_client.post("/api/research", json=body))
        runner.start()
        assert graph.started.wait(timeout=10)

        busy = test_client.post("/api/research", json=body)
        bad_provider = test_client.post("/api/research", json={**body, "provider": "anthropic"})
        graph.release.set()
        runner.join(timeout=10)
        second = _research(test_client)

    assert (busy.status_code, bad_provider.status_code) == (409, 400)
    assert second.status_code == 200, "only the two runs that started count against the limit of 2"
