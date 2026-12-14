import os
import sys
import pytest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from app.graph.builder import create_research_graph


@pytest.fixture
def graph():
    return create_research_graph()


@pytest.fixture(autouse=True)
def _isolate_from_deployment_env(monkeypatch):
    """Never let a developer's DATABASE_URL or a Vercel env leak into the offline suite."""
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("VERCEL", raising=False)
