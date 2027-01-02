from __future__ import annotations

import pytest

from app.config import settings
from app.infrastructure.llm.deepseek_provider import DeepSeekProvider
from app.infrastructure.llm.gemini_provider import GeminiProvider


@pytest.mark.parametrize(
    ("provider", "expected_model"),
    [
        ("openai", "gpt-4o"),
        ("gemini", "gemini-3.5-flash-lite"),
        ("deepseek", "deepseek-coder-v2:16b"),
    ],
)
def test_provider_without_model_uses_its_own_default(client, fake_llm, provider, expected_model):
    client.post("/api/review", json={"code": "x = 1", "provider": provider})

    assert fake_llm.calls[0][:2] == (provider, expected_model)


@pytest.mark.parametrize(
    "body",
    [
        {"provider": "openai", "model": "some-expensive-model"},
        {"provider": "gemini", "model": "gpt-4o"},
        {"provider": "unknown"},
    ],
)
def test_disallowed_choice_returns_error_event(client, fake_llm, body):
    response = client.post("/api/review", json={"code": "x = 1", **body})

    assert "event: error" in response.text
    assert fake_llm.calls == []


def test_missing_api_key_returns_error_event(client, fake_llm, monkeypatch):
    monkeypatch.setattr(settings, "GEMINI_API_KEY", "")

    response = client.post("/api/review", json={"code": "x = 1"})

    assert "set GEMINI_API_KEY" in response.text
    assert fake_llm.calls == []


def test_official_deepseek_api_requires_a_key(client, fake_llm, monkeypatch):
    monkeypatch.setattr(settings, "DEEPSEEK_BASE_URL", "https://api.deepseek.com")

    response = client.post("/api/review", json={"code": "x = 1", "provider": "deepseek"})

    assert "set DEEPSEEK_API_KEY" in response.text


@pytest.mark.parametrize(
    ("model", "temperature"),
    [("gemini-3.5-flash-lite", 1.0), ("gemini-2.5-flash-lite", 0.3)],
)
def test_gemini_temperature_depends_on_generation(model, temperature):
    chat = GeminiProvider(api_key="k", model=model, temperature=0.3)._build_chat_model()

    assert chat.temperature == temperature


def test_official_deepseek_api_disables_thinking():
    chat = DeepSeekProvider(
        api_key="k", base_url="https://api.deepseek.com"
    )._build_chat_model()

    assert chat.extra_body == {"thinking": {"type": "disabled"}}
    assert chat.stream_usage is True


def test_local_deepseek_server_needs_no_key():
    chat = DeepSeekProvider(
        api_key="", base_url="http://localhost:11434/v1"
    )._build_chat_model()

    assert chat.api_base == "http://localhost:11434/v1"
    assert chat.extra_body is None
