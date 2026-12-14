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
