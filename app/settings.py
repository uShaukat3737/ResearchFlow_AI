"""Environment configuration: the one module that names, loads and checks the app's variables.

Locally the variables come from `.env` in the project root (template: `.env.example`).
On Vercel they come from the project's Environment Variables; `.env` is not deployed.

Values are read from the process environment on every call rather than cached at import,
so changes made at runtime (the CLI's provider choice, tests) take effect.
"""
import logging
import os
from pathlib import Path
from typing import List, Optional

import dotenv

logger = logging.getLogger(__name__)

PROJECT_ROOT = Path(__file__).resolve().parent.parent
ENV_FILE = PROJECT_ROOT / ".env"

# LLM providers
PROVIDER_OPENAI = "openai"
PROVIDER_ANTHROPIC = "anthropic"
PROVIDER_GOOGLE = "google"
PROVIDER_OLLAMA = "ollama"
PROVIDER_GROQ = "groq"
PROVIDER_OPENROUTER = "openrouter"

# Variable names
OPENAI_API_KEY = "OPENAI_API_KEY"
ANTHROPIC_API_KEY = "ANTHROPIC_API_KEY"
GEMINI_API_KEY = "GEMINI_API_KEY"
GROQ_API_KEY = "GROQ_API_KEY"
OPENROUTER_API_KEY = "OPENROUTER_API_KEY"
TAVILY_API_KEY = "TAVILY_API_KEY"
LLM_PROVIDER = "LLM_PROVIDER"
OLLAMA_MODEL = "OLLAMA_MODEL"
GROQ_MODEL = "GROQ_MODEL"
DATABASE_URL = "DATABASE_URL"
# Research rate limits (ADR-010); 0 disables a limit.
RESEARCH_LIMIT_PER_CLIENT_PER_HOUR = "RESEARCH_LIMIT_PER_CLIENT_PER_HOUR"
RESEARCH_LIMIT_PER_DAY = "RESEARCH_LIMIT_PER_DAY"
# Set by Vercel itself in every build and function environment.
VERCEL = "VERCEL"

# Key-based providers in auto-detection priority order, with the variable holding each key.
PROVIDER_KEY_SETTINGS = (
    (PROVIDER_OPENAI, OPENAI_API_KEY),
    (PROVIDER_ANTHROPIC, ANTHROPIC_API_KEY),
    (PROVIDER_OPENROUTER, OPENROUTER_API_KEY),
    (PROVIDER_GOOGLE, GEMINI_API_KEY),
    (PROVIDER_GROQ, GROQ_API_KEY),
)
KNOWN_PROVIDERS = tuple(name for name, _ in PROVIDER_KEY_SETTINGS) + (PROVIDER_OLLAMA,)

ALL_SETTINGS = (
    OPENAI_API_KEY,
    ANTHROPIC_API_KEY,
    GEMINI_API_KEY,
    GROQ_API_KEY,
    OPENROUTER_API_KEY,
    TAVILY_API_KEY,
    LLM_PROVIDER,
    OLLAMA_MODEL,
    GROQ_MODEL,
    DATABASE_URL,
    RESEARCH_LIMIT_PER_CLIENT_PER_HOUR,
    RESEARCH_LIMIT_PER_DAY,
    VERCEL,
)
RATE_LIMIT_SETTINGS = (RESEARCH_LIMIT_PER_CLIENT_PER_HOUR, RESEARCH_LIMIT_PER_DAY)

# Template values (`your_...`, `placeholder`) count as absent, so an unedited copy of a
# template runs the offline mock fallback instead of sending a fake key to a provider.
PLACEHOLDER_MARKER = "your_"
PLACEHOLDER_VALUE = "placeholder"
POSTGRES_URL_SCHEMES = ("postgres://", "postgresql://")


def is_configured(value: Optional[str]) -> bool:
    """False for missing, blank and template values."""
    if value is None:
        return False
    value = value.strip()
    return bool(value) and PLACEHOLDER_MARKER not in value and value != PLACEHOLDER_VALUE


def get_setting(name: str, default: Optional[str] = None) -> Optional[str]:
    """The variable's stripped value, or `default` when it is absent, blank or a template value."""
    value = os.getenv(name)
    return value.strip() if is_configured(value) else default


def _parse_non_negative_int(value: str) -> Optional[int]:
    return int(value) if value.isdigit() else None


def get_int_setting(name: str, default: int) -> int:
    """The variable as a non-negative integer; `default` when it is absent or invalid.

    find_configuration_problems() reports invalid values.
    """
    value = get_setting(name)
    if value is None:
        return default
    parsed = _parse_non_negative_int(value)
    return default if parsed is None else parsed


def is_vercel() -> bool:
    return bool(os.getenv(VERCEL))


def load_environment() -> bool:
    """Loads the project's `.env` into the process environment, if the file exists.

    Variables already set in the environment win, so values injected by the platform are
    never shadowed by a stray file. VERCEL is only trusted from the platform: a file made by
    `vercel env pull` contains it, and loading it locally would refuse in-memory state and
    Ollama. Returns whether a file was loaded.
    """
    vercel_set_by_platform = VERCEL in os.environ
    loaded = dotenv.load_dotenv(ENV_FILE, override=False)
    if not vercel_set_by_platform and os.environ.pop(VERCEL, None) is not None:
        logger.warning(f"Ignored {VERCEL} from {ENV_FILE.name}: it is set by Vercel itself, never locally.")
    return loaded


def find_configuration_problems() -> List[str]:
    """Describes settings that are missing or inconsistent. Messages never include values."""
    problems: List[str] = []
    on_vercel = is_vercel()
    configured_providers = [name for name, var in PROVIDER_KEY_SETTINGS if get_setting(var)]

    requested = (get_setting(LLM_PROVIDER) or "").lower()
    # The value is never echoed: a key pasted into the wrong variable must not reach the logs.
    if requested and requested not in KNOWN_PROVIDERS:
        problems.append(
            f"{LLM_PROVIDER} is not a known provider ({', '.join(KNOWN_PROVIDERS)}); "
            "the provider is auto-detected from the configured keys instead."
        )
    elif requested == PROVIDER_OLLAMA and on_vercel:
        problems.append(
            f"{LLM_PROVIDER}=ollama cannot work on Vercel, where no local Ollama server is reachable. "
            "Use a hosted provider."
        )
    elif requested and requested != PROVIDER_OLLAMA and requested not in configured_providers:
        key_var = dict(PROVIDER_KEY_SETTINGS)[requested]
        problems.append(
            f"{LLM_PROVIDER}={requested} but {key_var} is not set; "
            "the provider is auto-detected from the configured keys instead."
        )

    if not configured_providers:
        key_vars = ", ".join(var for _, var in PROVIDER_KEY_SETTINGS)
        problems.append(f"No LLM provider key is set ({key_vars}); agents run on offline mock data.")

    if not get_setting(TAVILY_API_KEY):
        problems.append(f"{TAVILY_API_KEY} is not set; research uses canned mock search results.")

    database_url = get_setting(DATABASE_URL)
    if database_url is None:
        if on_vercel:
            problems.append(
                f"{DATABASE_URL} is not set. It is required on Vercel, where each request may run on "
                "a different instance; research requests will fail until it is set."
            )
    elif not database_url.lower().startswith(POSTGRES_URL_SCHEMES):
        problems.append(f"{DATABASE_URL} must be a PostgreSQL connection string (postgres:// or postgresql://).")

    invalid_limits = [name for name in RATE_LIMIT_SETTINGS if (value := get_setting(name)) is not None
                      and _parse_non_negative_int(value) is None]
    for name in invalid_limits:
        problems.append(f"{name} must be a whole number of 0 or more; its default is used instead.")
    # Defaults are never 0, so a limit reads as 0 only when it is explicitly disabled.
    if on_vercel and all(get_int_setting(name, default=1) == 0 for name in RATE_LIMIT_SETTINGS):
        problems.append(
            f"Every research rate limit is disabled ({', '.join(RATE_LIMIT_SETTINGS)} = 0): anyone with the "
            "URL can spend the provider and search quota."
        )

    return problems


def log_configuration_problems() -> None:
    for problem in find_configuration_problems():
        logger.warning(problem)
