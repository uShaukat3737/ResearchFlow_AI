"""Entry points must turn checkpointer failures into friendly messages (error-handling-policy)."""
import pytest

from app.memory.checkpoint import CheckpointerUnavailableError

FRIENDLY_REASON = "Could not connect to the checkpoint database configured in DATABASE_URL (PoolTimeout)."


def _raise_unavailable():
    raise CheckpointerUnavailableError(FRIENDLY_REASON)


def test_cli_reports_checkpointer_failure_without_traceback(monkeypatch, capsys):
    import main

    monkeypatch.setattr(main, "load_environment", lambda: False)
    # select_llm_provider writes LLM_PROVIDER; register it so monkeypatch restores it afterwards.
    monkeypatch.setenv("LLM_PROVIDER", "groq")
    monkeypatch.setattr("builtins.input", lambda _prompt="": "2")
    monkeypatch.setattr(main, "create_research_graph", _raise_unavailable)

    with pytest.raises(SystemExit) as exc_info:
        main.main()

    out = capsys.readouterr()
    assert exc_info.value.code == 1
    assert FRIENDLY_REASON in out.err
    assert "Traceback" not in out.out + out.err


def test_streamlit_reports_checkpointer_failure_without_traceback(monkeypatch):
    from streamlit.testing.v1 import AppTest

    import app.graph.builder as builder

    monkeypatch.setattr("dotenv.load_dotenv", lambda *args, **kwargs: None)
    monkeypatch.setenv("LLM_PROVIDER", "groq")
    monkeypatch.setattr(builder, "create_research_graph", _raise_unavailable)

    at = AppTest.from_file("../streamlit_app.py", default_timeout=30).run()

    assert not at.exception, [e.message for e in at.exception]
    assert any(FRIENDLY_REASON in e.value for e in at.error)
