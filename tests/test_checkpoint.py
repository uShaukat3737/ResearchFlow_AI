"""Checkpointer selection tests (ADR-007)."""
import pytest
from langgraph.checkpoint.memory import MemorySaver

from app.memory import checkpoint


@pytest.mark.parametrize("db_url", [None, "", "   ", "placeholder", "postgresql://your_user:your_password@host/db"])
def test_get_checkpointer_falls_back_to_memory_saver_without_real_database_url(monkeypatch, db_url):
    if db_url is None:
        monkeypatch.delenv("DATABASE_URL", raising=False)
    else:
        monkeypatch.setenv("DATABASE_URL", db_url)

    saver = checkpoint.get_checkpointer()

    assert isinstance(saver, MemorySaver)
    assert saver is not checkpoint.get_checkpointer(), "each call must return an isolated MemorySaver"
