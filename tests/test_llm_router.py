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


def test_configured_providers_lists_only_providers_with_real_keys_in_priority_order(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "gsk-real")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-real-openai")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "your_anthropic_key")
    monkeypatch.setenv("GEMINI_API_KEY", "placeholder")
    monkeypatch.setattr(llm_router, "_ollama_available", lambda: False)

    assert llm_router.get_configured_providers() == [llm_router.PROVIDER_OPENAI, llm_router.PROVIDER_GROQ]


@pytest.mark.parametrize("on_vercel, installed, expected", [(False, True, True), (True, True, False), (False, False, False)])
def test_ollama_is_offered_only_locally_when_installed(monkeypatch, on_vercel, installed, expected):
    if on_vercel:
        monkeypatch.setenv("VERCEL", "1")
    else:
        monkeypatch.delenv("VERCEL", raising=False)
    monkeypatch.setattr("importlib.util.find_spec", lambda name: object() if installed else None)

    assert (llm_router.PROVIDER_OLLAMA in llm_router.get_configured_providers()) is expected
