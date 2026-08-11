"""LLM provider status endpoint."""
from fastapi import APIRouter, Depends
from pydantic import BaseModel

from app.api.v1.auth import get_current_user
from app.core.config import get_settings
from app.llm.provider import OllamaProvider, get_llm_provider

router = APIRouter(tags=["llm"])
settings = get_settings()


class LLMStatus(BaseModel):
    provider: str
    model: str
    reachable: bool
    note: str = ""


@router.get("/llm/status", response_model=LLMStatus, dependencies=[Depends(get_current_user)])
def llm_status() -> LLMStatus:
    provider = get_llm_provider()
    if isinstance(provider, OllamaProvider):
        reachable = provider.is_reachable()
        note = "" if reachable else "Ollama unreachable; AI features degrade gracefully."
        return LLMStatus(provider=provider.name, model=provider.model, reachable=reachable, note=note)
    return LLMStatus(
        provider=provider.name, model="deterministic-stub", reachable=True,
        note="Stub provider: deterministic, evidence-grounded output for sandbox/CI.",
    )
