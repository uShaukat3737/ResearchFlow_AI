import os
import sys
import pytest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from app import settings
from app.graph.builder import create_research_graph


@pytest.fixture
def graph():
    return create_research_graph()


@pytest.fixture(autouse=True)
def _isolate_from_deployment_env(monkeypatch):
    """Never let a developer's keys, DATABASE_URL or a Vercel env leak into the offline suite.

    setenv before delenv records each variable's original state, so anything a test loads into
    os.environ (e.g. importing api/index.py, which reads .env) is removed again afterwards.
    """
    for name in settings.ALL_SETTINGS:
        monkeypatch.setenv(name, "")
        monkeypatch.delenv(name)
