"""Test setup. Settings are read at import time, so the environment is fixed
before anything from `app` is imported. Environment variables win over .env,
so tests never use your real keys or database.
"""

from __future__ import annotations

import os

API_KEY = "test-api-key-0123456789-0123456789"

TEST_ENV = {
    "API_KEY": API_KEY,
    "DATABASE_URL": "",
    "SUPABASE_URL": "https://test.supabase.co",
    "SUPABASE_PUBLISHABLE_KEY": "sb_publishable_test",
    "AUTH_RATE_LIMIT": "1000/minute",
    "OPENAI_API_KEY": "test-openai",
    "GEMINI_API_KEY": "test-gemini",
    "DEEPSEEK_API_KEY": "",
    "DEEPSEEK_BASE_URL": "http://localhost:11434/v1",
    "DEFAULT_PROVIDER": "gemini",
    "REVIEW_FALLBACKS": "",
    "FALLBACK_FIRST_CHUNK_SECONDS": "30",
    "OPENAI_MODELS": "gpt-4o,gpt-4o-mini",
    "GEMINI_MODELS": "gemini-3.5-flash-lite,gemini-2.5-flash-lite",
    "DEEPSEEK_MODELS": "deepseek-coder-v2:16b",
    "LLM_TEMPERATURE": "0.3",
    "DATABASE_PATH": "unused-each-test-sets-its-own.db",
    "HOST": "127.0.0.1",
    "PORT": "8000",
    "CORS_ORIGINS": "http://localhost:3000",
    "LOG_LEVEL": "WARNING",
    "REVIEW_RATE_LIMIT": "1000/minute",
    "HISTORY_RATE_LIMIT": "1000/minute",
    "CACHE_TTL_SECONDS": "900",
    "MAX_BODY_SIZE": "100000",
    "MAX_TOKENS": "4096",
    "LLM_TIMEOUT_SECONDS": "120",
    "LLM_MAX_RETRIES": "1",
    "OPENROUTER_API_KEY": "test-openrouter",
    "OPENROUTER_MODELS": "nvidia/nemotron-3.5-lightning:free",
}
os.environ.update(TEST_ENV)
os.environ["LANGSMITH_TRACING"] = "false"

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from langchain_core.messages import AIMessageChunk  # noqa: E402

from app.config import settings  # noqa: E402
from app.infrastructure.llm.factory_provider import LLMProviderFactory  # noqa: E402
from app.main import app  # noqa: E402


class FakeChatModel:
    """Stands in for the LangChain model: no network, records each call."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str, str]] = []
        self.chunks: list[str | list | AIMessageChunk] = [
            "### [ISSUE-1] L1 · blocking · Bad name\n",
            "why",
        ]

    def for_provider(self, provider):
        model = self

        class Bound:
            async def astream(self, messages):
                model.calls.append(
                    (provider.provider_name, provider.model_name, messages[-1].content)
                )
                for content in model.chunks:
                    if isinstance(content, AIMessageChunk):
                        yield content
                    else:
                        yield AIMessageChunk(content=content)

        return Bound()


@pytest.fixture
def fake_llm(monkeypatch: pytest.MonkeyPatch) -> FakeChatModel:
    fake = FakeChatModel()
    for provider_class in LLMProviderFactory.PROVIDER_MAP.values():
        monkeypatch.setattr(
            provider_class, "_build_chat_model", lambda self: fake.for_provider(self)
        )
    return fake


@pytest.fixture
def client(tmp_path, monkeypatch: pytest.MonkeyPatch, fake_llm: FakeChatModel):
    monkeypatch.setattr(settings, "DATABASE_PATH", str(tmp_path / "reviews.db"))
    with TestClient(app, headers={"X-API-Key": API_KEY}) as test_client:
        yield test_client
