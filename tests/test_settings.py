"""Environment configuration: loading .env, the placeholder rule and configuration checks."""
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from app import settings

PROJECT_ROOT = Path(__file__).resolve().parent.parent
ENV_EXAMPLE = PROJECT_ROOT / ".env.example"


@pytest.fixture
def clean_env(monkeypatch):
    """No configuration variable set, whatever the developer's shell holds.

    setenv before delenv records each variable's original state, so values that a test's
    load_environment() writes into os.environ are removed again afterwards.
    """
    for name in settings.ALL_SETTINGS:
        monkeypatch.setenv(name, "")
        monkeypatch.delenv(name)
    return monkeypatch


@pytest.mark.parametrize("value", [None, "", "   ", "placeholder", "sk-your_openai_key", "tvly-your_tavily_key_here"])
def test_absent_and_template_values_are_not_configured(value):
    assert not settings.is_configured(value)


def test_real_value_is_configured():
    assert settings.is_configured("sk-proj-abc123")


def test_get_setting_strips_value_and_treats_placeholders_as_absent(clean_env):
    clean_env.setenv(settings.GROQ_MODEL, "  llama-3.1-8b-instant  ")
    clean_env.setenv(settings.OPENAI_API_KEY, "placeholder")

    assert settings.get_setting(settings.GROQ_MODEL) == "llama-3.1-8b-instant"
    assert settings.get_setting(settings.OPENAI_API_KEY) is None
    assert settings.get_setting(settings.OLLAMA_MODEL, "llama3.1") == "llama3.1"


def test_env_file_is_loaded_from_the_project_root_whatever_the_working_directory(clean_env, tmp_path):
    clean_env.chdir(tmp_path)
    (tmp_path / ".env").write_text("TAVILY_API_KEY=tvly-from-working-directory\n", encoding="utf-8")
    loaded = []
    clean_env.setattr(settings.dotenv, "load_dotenv", lambda path, **kwargs: loaded.append(path) or False)

    settings.load_environment()

    assert loaded == [PROJECT_ROOT / ".env"]
    assert settings.TAVILY_API_KEY not in os.environ


def test_load_environment_reads_env_file_without_overriding_real_variables(clean_env, tmp_path):
    env_file = tmp_path / ".env"
    env_file.write_text("TAVILY_API_KEY=tvly-from-file\nGROQ_MODEL=from-file\n", encoding="utf-8")
    clean_env.setattr(settings, "ENV_FILE", env_file)
    # Vercel injects project variables into the process; a stray .env must never shadow them.
    clean_env.setenv(settings.GROQ_MODEL, "from-platform")

    assert settings.load_environment() is True
    assert os.environ[settings.TAVILY_API_KEY] == "tvly-from-file"
    assert os.environ[settings.GROQ_MODEL] == "from-platform"


def test_vercel_marker_from_env_file_is_ignored_locally(clean_env, tmp_path, caplog):
    """`vercel env pull .env` writes VERCEL=1; loading it locally would refuse MemorySaver and Ollama."""
    env_file = tmp_path / ".env"
    env_file.write_text("VERCEL=1\nTAVILY_API_KEY=tvly-from-file\n", encoding="utf-8")
    clean_env.setattr(settings, "ENV_FILE", env_file)

    with caplog.at_level("WARNING", logger=settings.__name__):
        settings.load_environment()

    assert not settings.is_vercel()
    assert os.environ[settings.TAVILY_API_KEY] == "tvly-from-file"
    assert any(settings.VERCEL in r.getMessage() for r in caplog.records)


def test_vercel_marker_set_by_the_platform_is_kept(clean_env, tmp_path):
    env_file = tmp_path / ".env"
    env_file.write_text("VERCEL=1\n", encoding="utf-8")
    clean_env.setattr(settings, "ENV_FILE", env_file)
    clean_env.setenv(settings.VERCEL, "1")

    settings.load_environment()

    assert settings.is_vercel()


def test_load_environment_without_env_file_is_a_no_op(clean_env, tmp_path):
    clean_env.setattr(settings, "ENV_FILE", tmp_path / "missing.env")
    assert settings.load_environment() is False


def test_complete_local_configuration_has_no_problems(clean_env):
    clean_env.setenv(settings.OPENAI_API_KEY, "sk-real")
    clean_env.setenv(settings.TAVILY_API_KEY, "tvly-real")
    clean_env.setenv(settings.LLM_PROVIDER, "OpenAI")

    assert settings.find_configuration_problems() == []


def test_complete_vercel_configuration_has_no_problems(clean_env):
    clean_env.setenv(settings.VERCEL, "1")
    clean_env.setenv(settings.GROQ_API_KEY, "gsk-real")
    clean_env.setenv(settings.TAVILY_API_KEY, "tvly-real")
    clean_env.setenv(settings.DATABASE_URL, "postgresql://user:secret@db.example.com/app?sslmode=require")

    assert settings.find_configuration_problems() == []


def test_missing_keys_are_reported_as_mock_mode(clean_env):
    problems = settings.find_configuration_problems()

    assert any("mock" in p and settings.OPENAI_API_KEY in p for p in problems)
    assert any(settings.TAVILY_API_KEY in p for p in problems)


def test_unknown_llm_provider_is_reported(clean_env):
    clean_env.setenv(settings.OPENAI_API_KEY, "sk-real")
    clean_env.setenv(settings.TAVILY_API_KEY, "tvly-real")
    clean_env.setenv(settings.LLM_PROVIDER, "mistral")

    [problem] = settings.find_configuration_problems()
    assert settings.LLM_PROVIDER in problem


def test_llm_provider_value_is_never_logged(clean_env):
    """A key pasted into the wrong variable must not reach the deployment logs."""
    clean_env.setenv(settings.OPENAI_API_KEY, "sk-real")
    clean_env.setenv(settings.TAVILY_API_KEY, "tvly-real")
    clean_env.setenv(settings.LLM_PROVIDER, "sk-proj-secretvalue123")

    [problem] = settings.find_configuration_problems()
    assert "secretvalue123" not in problem


def test_llm_provider_without_its_key_is_reported(clean_env):
    clean_env.setenv(settings.OPENAI_API_KEY, "sk-real")
    clean_env.setenv(settings.TAVILY_API_KEY, "tvly-real")
    clean_env.setenv(settings.LLM_PROVIDER, settings.PROVIDER_GROQ)

    [problem] = settings.find_configuration_problems()
    assert settings.GROQ_API_KEY in problem


def test_ollama_on_vercel_is_reported(clean_env):
    clean_env.setenv(settings.VERCEL, "1")
    clean_env.setenv(settings.OPENAI_API_KEY, "sk-real")
    clean_env.setenv(settings.TAVILY_API_KEY, "tvly-real")
    clean_env.setenv(settings.DATABASE_URL, "postgres://u:p@h/db")
    clean_env.setenv(settings.LLM_PROVIDER, settings.PROVIDER_OLLAMA)

    [problem] = settings.find_configuration_problems()
    assert "Ollama" in problem and "Vercel" in problem


def test_vercel_without_database_url_is_reported(clean_env):
    clean_env.setenv(settings.VERCEL, "1")
    clean_env.setenv(settings.OPENAI_API_KEY, "sk-real")
    clean_env.setenv(settings.TAVILY_API_KEY, "tvly-real")

    [problem] = settings.find_configuration_problems()
    assert settings.DATABASE_URL in problem and "Vercel" in problem


def test_non_postgres_database_url_is_reported_without_echoing_it(clean_env):
    clean_env.setenv(settings.OPENAI_API_KEY, "sk-real")
    clean_env.setenv(settings.TAVILY_API_KEY, "tvly-real")
    clean_env.setenv(settings.DATABASE_URL, "mysql://admin:hunter2@db.example.com/app")

    [problem] = settings.find_configuration_problems()
    assert settings.DATABASE_URL in problem
    assert "hunter2" not in problem, "never log credentials from DATABASE_URL"


def test_log_configuration_problems_warns_once_per_problem(clean_env, caplog):
    with caplog.at_level("WARNING", logger=settings.__name__):
        settings.log_configuration_problems()

    assert [r.getMessage() for r in caplog.records] == settings.find_configuration_problems()


def _example_assignments():
    pattern = re.compile(r"^([A-Z][A-Z0-9_]*)=(.*)$")
    return dict(m.groups() for line in ENV_EXAMPLE.read_text(encoding="utf-8").splitlines() if (m := pattern.match(line)))


def test_env_example_documents_every_setting_except_platform_ones():
    documented = set(_example_assignments())
    assert documented == set(settings.ALL_SETTINGS) - {settings.VERCEL}


def _code_defaults():
    from app.server import rate_limit
    from app.utils import llm_router

    return {
        settings.OLLAMA_MODEL: llm_router.DEFAULT_OLLAMA_MODEL,
        settings.GROQ_MODEL: llm_router.DEFAULT_GROQ_MODEL,
        settings.RESEARCH_LIMIT_PER_CLIENT_PER_HOUR: str(rate_limit.DEFAULT_LIMIT_PER_CLIENT_PER_HOUR),
        settings.RESEARCH_LIMIT_PER_DAY: str(rate_limit.DEFAULT_LIMIT_PER_DAY),
    }


def test_env_example_values_keep_a_fresh_copy_in_offline_mode():
    """`cp .env.example .env` must not send template strings to a provider as real keys."""
    without_default = {name: value for name, value in _example_assignments().items() if name not in _code_defaults()}
    assert without_default and all(not settings.is_configured(value) for value in without_default.values())


def test_env_example_shows_the_code_defaults():
    """The template documents the real defaults, so a fresh copy behaves exactly like an absent setting."""
    assignments = _example_assignments()
    assert {name: assignments[name] for name in _code_defaults()} == _code_defaults()


@pytest.mark.skipif(
    shutil.which("git") is None or not (PROJECT_ROOT / ".git").exists(), reason="not a git checkout"
)
@pytest.mark.parametrize("path, ignored", [(".env", True), (".env.local", True), (".env.example", False)])
def test_git_ignores_env_files_but_tracks_the_template(path, ignored):
    result = subprocess.run(["git", "check-ignore", "-q", path], cwd=PROJECT_ROOT)
    assert result.returncode == (0 if ignored else 1)


def test_int_setting_uses_default_when_absent_and_parses_valid_values(clean_env):
    assert settings.get_int_setting(settings.RESEARCH_LIMIT_PER_DAY, 500) == 500
    clean_env.setenv(settings.RESEARCH_LIMIT_PER_DAY, " 0 ")
    assert settings.get_int_setting(settings.RESEARCH_LIMIT_PER_DAY, 500) == 0


@pytest.mark.parametrize("value", ["-1", "ten", "2.5"])
def test_invalid_int_setting_falls_back_to_default_and_is_reported(clean_env, value):
    clean_env.setenv(settings.OPENAI_API_KEY, "sk-real")
    clean_env.setenv(settings.TAVILY_API_KEY, "tvly-real")
    clean_env.setenv(settings.RESEARCH_LIMIT_PER_CLIENT_PER_HOUR, value)

    assert settings.get_int_setting(settings.RESEARCH_LIMIT_PER_CLIENT_PER_HOUR, 20) == 20
    [problem] = settings.find_configuration_problems()
    assert settings.RESEARCH_LIMIT_PER_CLIENT_PER_HOUR in problem


def test_disabling_every_rate_limit_on_vercel_is_reported(clean_env):
    clean_env.setenv(settings.VERCEL, "1")
    clean_env.setenv(settings.OPENAI_API_KEY, "sk-real")
    clean_env.setenv(settings.TAVILY_API_KEY, "tvly-real")
    clean_env.setenv(settings.DATABASE_URL, "postgres://u:p@h/db")
    clean_env.setenv(settings.RESEARCH_LIMIT_PER_CLIENT_PER_HOUR, "0")
    clean_env.setenv(settings.RESEARCH_LIMIT_PER_DAY, "0")

    [problem] = settings.find_configuration_problems()
    assert "rate limit" in problem.lower()
