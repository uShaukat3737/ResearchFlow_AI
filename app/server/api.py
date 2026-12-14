"""HTTP API for the web UI. `api/index.py` exposes it as a Vercel Python function."""
import uuid
from typing import List, Optional

from fastapi import FastAPI
from pydantic import BaseModel

from app.utils.llm_router import (
    PROVIDER_ANTHROPIC,
    PROVIDER_GOOGLE,
    PROVIDER_GROQ,
    PROVIDER_OLLAMA,
    PROVIDER_OPENAI,
    get_configured_providers,
)

PROVIDER_LABELS = {
    PROVIDER_OPENAI: "OpenAI",
    PROVIDER_ANTHROPIC: "Anthropic",
    PROVIDER_GOOGLE: "Google Gemini",
    PROVIDER_GROQ: "Groq",
    PROVIDER_OLLAMA: "Ollama (local)",
}


class ProviderOption(BaseModel):
    id: str
    label: str


class ProvidersResponse(BaseModel):
    providers: List[ProviderOption]
    # None means no provider is configured: the pipeline runs on offline mock data.
    default: Optional[str]


class SessionResponse(BaseModel):
    thread_id: str


def create_api() -> FastAPI:
    api = FastAPI(title="ResearchFlow AI", docs_url=None, redoc_url=None, openapi_url=None)

    @api.get("/api/providers", response_model=ProvidersResponse)
    def list_providers() -> ProvidersResponse:
        configured = get_configured_providers()
        return ProvidersResponse(
            providers=[ProviderOption(id=p, label=PROVIDER_LABELS[p]) for p in configured],
            default=configured[0] if configured else None,
        )

    @api.post("/api/sessions", response_model=SessionResponse, status_code=201)
    def create_session() -> SessionResponse:
        # Server-issued uuid4 (ADR-005): the thread id is the only boundary between
        # conversations in the shared checkpoint store, so it must be unguessable.
        return SessionResponse(thread_id=str(uuid.uuid4()))

    return api
