from __future__ import annotations

from dataclasses import dataclass

import structlog
from fastapi import Request

from app.config import settings
from app.infrastructure import LLMProviderFactory, SQLiteReviewRepository, MemoryCache
from app.infrastructure.llm.deepseek_provider import is_official_api
from app.infrastructure.llm.fallback_provider import FallbackLLMProvider
from app.infrastructure.auth.supabase import SupabaseAuth
from app.infrastructure.database.postgres import PostgresReviewRepository
from app.application import ReviewService, ResponseParser
from app.domain import LLMProvider, ProviderSelectionError, ReviewRepository

logger = structlog.get_logger(__name__)


@dataclass(frozen=True)
class ProviderConfig:
    api_key: str
    models: list[str]
    key_variable: str
    requires_key: bool = True
    base_url: str | None = None

    @property
    def is_configured(self) -> bool:
        return bool(self.api_key) or not self.requires_key


def get_provider_config(provider: str) -> ProviderConfig:
    """Resolve key, allowed models and URL for a supported provider."""
    if provider == "openai":
        return ProviderConfig(settings.OPENAI_API_KEY, settings.OPENAI_MODELS, "OPENAI_API_KEY")
    if provider == "gemini":
        return ProviderConfig(settings.GEMINI_API_KEY, settings.GEMINI_MODELS, "GEMINI_API_KEY")
    if provider == "deepseek":
        return ProviderConfig(
            settings.DEEPSEEK_API_KEY,
            settings.DEEPSEEK_MODELS,
            "DEEPSEEK_API_KEY",
            requires_key=is_official_api(settings.DEEPSEEK_BASE_URL),
            base_url=settings.DEEPSEEK_BASE_URL,
        )
    if provider == "openrouter":
        return ProviderConfig(settings.OPENROUTER_API_KEY, settings.OPENROUTER_MODELS, "OPENROUTER_API_KEY")
    raise ValueError(f"No configuration for provider '{provider}'")


def _build_provider(name: str, config: ProviderConfig, model: str, max_retries: int) -> LLMProvider:
    return LLMProviderFactory.create(
        provider=name,
        api_key=config.api_key,
        model=model,
        temperature=settings.LLM_TEMPERATURE,
        max_tokens=settings.MAX_TOKENS,
        base_url=config.base_url,
        timeout=settings.LLM_TIMEOUT_SECONDS,
        max_retries=max_retries,
    )


def _fallback_steps() -> list[LLMProvider]:
    steps: list[LLMProvider] = []
    for entry in settings.REVIEW_FALLBACKS:
        name, _, model = entry.partition(":")
        config = get_provider_config(name) if name in LLMProviderFactory.PROVIDER_MAP else None
        if config is None or not config.is_configured:
            logger.warning("llm_fallback_skipped", entry=entry)
            continue
        # No retries: the next step is the retry.
        steps.append(_build_provider(name, config, model, max_retries=0))
    return steps


def _make_provider(provider: str | None, model: str | None) -> LLMProvider:
    # An explicit choice is respected: the chain only replaces the default.
    if provider is None and model is None and (steps := _fallback_steps()):
        return FallbackLLMProvider(steps, settings.FALLBACK_FIRST_CHUNK_SECONDS)

    resolved = (provider or settings.DEFAULT_PROVIDER).lower()
    if resolved not in LLMProviderFactory.PROVIDER_MAP:
        supported = ", ".join(LLMProviderFactory.PROVIDER_MAP.keys())
        raise ProviderSelectionError(
            f"Unsupported provider '{resolved}'. Supported: {supported}"
        )

    config = get_provider_config(resolved)
    if not config.is_configured:
        raise ProviderSelectionError(
            f"Provider '{resolved}' is not configured: set {config.key_variable}"
        )

    resolved_model = model or config.models[0]
    if resolved_model not in config.models:
        allowed = ", ".join(config.models)
        raise ProviderSelectionError(
            f"Model '{resolved_model}' is not allowed for '{resolved}'. Allowed: {allowed}"
        )

    return _build_provider(resolved, config, resolved_model, settings.LLM_MAX_RETRIES)


@dataclass
class Resources:
    """What lives as long as the application: created at startup, closed at shutdown."""

    repository: ReviewRepository
    review_service: ReviewService
    # None if login is not configured. Shared: it caches the signing keys.
    auth: SupabaseAuth | None

    async def close(self) -> None:
        await self.review_service.close()  # before the database it writes to
        await self.repository.close()


def create_resources() -> Resources:
    repository: ReviewRepository = (
        PostgresReviewRepository(dsn=settings.DATABASE_URL)
        if settings.DATABASE_URL
        else SQLiteReviewRepository(db_path=settings.DATABASE_PATH)
    )
    auth = None
    if settings.SUPABASE_URL:
        auth = SupabaseAuth(
            url=settings.SUPABASE_URL,
            publishable_key=settings.SUPABASE_PUBLISHABLE_KEY,
            audience=settings.SUPABASE_JWT_AUDIENCE,
        )
    service = ReviewService(
        provider_factory=_make_provider,
        repository=repository,
        parser=ResponseParser(),
        cache=MemoryCache(ttl_seconds=settings.CACHE_TTL_SECONDS),
    )
    return Resources(repository=repository, review_service=service, auth=auth)


def get_resources(request: Request) -> Resources:
    resources: Resources = request.app.state.resources
    return resources


def get_review_service(request: Request) -> ReviewService:
    return get_resources(request).review_service


def get_supabase_auth(request: Request) -> SupabaseAuth | None:
    return get_resources(request).auth
