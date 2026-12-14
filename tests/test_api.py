"""HTTP API used by the web UI (app/server)."""
import pytest
from fastapi.testclient import TestClient

from app.server.api import create_api
from app.utils import llm_router

KEY_ENV_VARS = ("OPENAI_API_KEY", "ANTHROPIC_API_KEY", "GEMINI_API_KEY", "GROQ_API_KEY", "TAVILY_API_KEY", "LLM_PROVIDER")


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
