from __future__ import annotations
import math
import time
from contextlib import asynccontextmanager
from collections.abc import AsyncIterator
import structlog
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware

from slowapi.errors import RateLimitExceeded
from fastapi.responses import JSONResponse

from app.api import router
from app.api.auth import router as auth_router
from app.api.providers import router as providers_router
from app.api.dependencies import create_resources, get_provider_config
from app.api.limiter import limiter
from app.config import settings, configure_logging
from app.infrastructure.llm.factory_provider import LLMProviderFactory
from app.middleware import SecurityHeadersMiddleware, RequestSizeLimitMiddleware, RequestIdMiddleware


async def _rate_limit_handler(
    request: Request,
    exc: Exception,
) -> JSONResponse:
    """Convert RateLimitExceeded into a proper 429 JSON response."""
    assert isinstance(exc, RateLimitExceeded)
    headers = {}
    # Set by slowapi before raising: the limit that was hit and its key.
    current = getattr(request.state, "view_rate_limit", None)
    if current is not None:
        item, identifiers = current
        reset_at, _ = limiter.limiter.get_window_stats(item, *identifiers)
        headers["Retry-After"] = str(max(1, math.ceil(reset_at - time.time())))
    return JSONResponse(
        status_code=429,
        content={"detail": "Too many requests. Please try again later."},
        headers=headers,
    )

configure_logging(settings.LOG_LEVEL)

@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    default_provider = settings.DEFAULT_PROVIDER.lower()
    if default_provider not in LLMProviderFactory.PROVIDER_MAP:
        supported = ", ".join(LLMProviderFactory.PROVIDER_MAP.keys())
        raise RuntimeError(
            f"Invalid DEFAULT_PROVIDER '{settings.DEFAULT_PROVIDER}'. "
            f"Supported: {supported}. Fix it in .env"
        )

    # Warn instead of failing, so a fresh clone boots before keys are added.
    config = get_provider_config(default_provider)
    if not config.is_configured:
        structlog.get_logger(__name__).warning(
            "default_provider_not_configured",
            provider=default_provider,
            missing=config.key_variable,
        )
    if not settings.API_KEY and not settings.SUPABASE_URL:
        structlog.get_logger(__name__).warning(
            "authentication_not_configured",
            detail="Every request will get 401: set API_KEY or SUPABASE_URL",
        )
    resources = create_resources()
    app.state.resources = resources
    yield
    await resources.close()


app = FastAPI(
    title="Refactorly API",
    description="Code review copilot powered by LLMs",
    version="0.1.0",
    lifespan=lifespan,
    docs_url="/docs" if settings.DOCS_ENABLED else None,
    redoc_url="/redoc" if settings.DOCS_ENABLED else None,
    openapi_url="/openapi.json" if settings.DOCS_ENABLED else None,
)

app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_handler)
app.add_middleware(RequestSizeLimitMiddleware, max_size=settings.MAX_BODY_SIZE)
app.add_middleware(SecurityHeadersMiddleware)
app.add_middleware(RequestIdMiddleware) 
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.CORS_ORIGINS,
    # Tokens travel in headers, not cookies.
    allow_credentials=False,
    allow_methods=["GET", "POST", "DELETE"],
    allow_headers=["Authorization", "Content-Type", "X-API-Key"],
)


app.include_router(auth_router)
app.include_router(router)
app.include_router(providers_router)
