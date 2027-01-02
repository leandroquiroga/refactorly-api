"""Contract the web frontend relies on."""

from __future__ import annotations

import json
from types import SimpleNamespace

from limits import parse
from slowapi.errors import RateLimitExceeded

from app.api.limiter import limiter
from app.config import settings
from app.main import _rate_limit_handler


def done_event(client, body: dict) -> dict:
    with client.stream("POST", "/api/review", json=body) as response:
        lines = response.read().decode().split("\r\n")
    index = lines.index("event: done")
    return json.loads(lines[index + 1].removeprefix("data: "))


def test_detected_language_is_stored(client, fake_llm):
    fake_llm.chunks = ["<!-- language: python -->\n", "Sin problemas."]
    review = done_event(client, {"code": "x = 1"})
    assert review["language"] == "python"
    assert client.get(f"/api/review/{review['id']}").json()["language"] == "python"


def test_requested_language_wins_over_the_detected_one(client, fake_llm):
    fake_llm.chunks = ["<!-- language: ruby -->\n", "Sin problemas."]
    assert done_event(client, {"code": "x = 2", "language": "python"})["language"] == "python"


def test_unsafe_detected_language_is_dropped(client, fake_llm):
    fake_llm.chunks = ["<!-- language: <script> -->\n", "Sin problemas."]
    assert done_event(client, {"code": "x = 3"})["language"] is None


def test_providers_lists_only_configured_ones(client, monkeypatch):
    monkeypatch.setattr(settings, "OPENAI_API_KEY", "")
    body = client.get("/api/providers").json()
    assert body["default_provider"] == "gemini"
    names = [provider["name"] for provider in body["providers"]]
    assert "gemini" in names and "openai" not in names
    assert body["providers"][names.index("gemini")]["models"] == settings.GEMINI_MODELS
    assert "test-gemini" not in json.dumps(body)


def test_providers_requires_authentication(client):
    client.headers.pop("X-API-Key")
    assert client.get("/api/providers").status_code == 401


async def _call_handler() -> str:
    item = parse("1/minute")
    identifiers = ["retry-after-test", "scope"]
    limiter.limiter.hit(item, *identifiers)
    request = SimpleNamespace(state=SimpleNamespace(view_rate_limit=(item, identifiers)))
    error = RateLimitExceeded.__new__(RateLimitExceeded)
    response = await _rate_limit_handler(request, error)  # type: ignore[arg-type]
    assert response.status_code == 429
    return response.headers["Retry-After"]


def test_rate_limit_response_says_when_to_retry():
    import asyncio

    assert 1 <= int(asyncio.run(_call_handler())) <= 61
