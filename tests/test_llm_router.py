"""LLM router provider selection for the HTTP API."""
import pytest

from app.utils import llm_router

KEY_ENV_VARS = ("OPENAI_API_KEY", "ANTHROPIC_API_KEY", "GEMINI_API_KEY", "GROQ_API_KEY", "LLM_PROVIDER")


@pytest.fixture(autouse=True)
def _no_ambient_provider_keys(monkeypatch):
    for name in KEY_ENV_VARS:
        monkeypatch.delenv(name, raising=False)


def test_provider_override_selects_provider_for_current_context_only(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-real-openai")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-real")

    with llm_router.provider_override(llm_router.PROVIDER_ANTHROPIC):
        assert llm_router.get_active_provider() == (llm_router.PROVIDER_ANTHROPIC, "sk-ant-real")

    assert llm_router.get_active_provider()[0] == llm_router.PROVIDER_OPENAI, "override must not outlive its block"
