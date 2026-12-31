from __future__ import annotations

from fastapi import APIRouter, Depends, Request

from app.api.dependencies import get_provider_config
from app.api.limiter import limiter
from app.api.schemas import ProviderInfo, ProvidersResponse
from app.api.security import get_current_user
from app.config import settings
from app.domain import AuthUser
from app.infrastructure.llm.factory_provider import LLMProviderFactory

router = APIRouter(prefix="/api/providers", tags=["providers"])


@router.get("", response_model=ProvidersResponse)
@limiter.limit(settings.HISTORY_RATE_LIMIT)
async def list_providers(request: Request, user: AuthUser = Depends(get_current_user)) -> ProvidersResponse:
    """Configured providers and their allowed models. Never exposes keys or URLs."""
    providers = []
    for name in LLMProviderFactory.PROVIDER_MAP:
        config = get_provider_config(name)
        if config.is_configured:
            providers.append(ProviderInfo(name=name, models=config.models))
    return ProvidersResponse(default_provider=settings.DEFAULT_PROVIDER.lower(), providers=providers)
