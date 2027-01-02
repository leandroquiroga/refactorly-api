"""The fallback chain and the error messages. No network and no quota."""

from __future__ import annotations

import asyncio

import pytest
from pydantic import ValidationError

from app.application.services.errors import public_error_message
from app.config import settings
from app.config.settings import Settings
from app.domain import LLMProviderError
from app.infrastructure.llm.fallback_provider import FallbackLLMProvider


class Step:
    """A provider that sends some chunks and then fails, waits or finishes."""

    def __init__(self, name, chunks=(), error=None, delay=0.0):
        self.provider_name = self.model_name = name
        self.chunks, self.error, self.delay = chunks, error, delay
        self.calls = 0

    async def stream(self, system_prompt, user_message):
        self.calls += 1
        await asyncio.sleep(self.delay)
        for chunk in self.chunks:
            yield chunk
        if self.error:
            raise self.error


def run(*steps, timeout=30.0):
    provider = FallbackLLMProvider(list(steps), timeout)

    async def collect():
        return [chunk async for chunk in provider.stream("system", "user")]

    return provider, asyncio.run(collect())


@pytest.mark.parametrize(
    "broken",
    [Step("a", error=RuntimeError("down")), Step("a"), Step("a", ["late"], delay=1)],
    ids=["error", "empty", "too slow"],
)
def test_jumps_to_the_next_step(broken):
    provider, chunks = run(broken, Step("b", ["ok"]), timeout=0.05)

    assert chunks == ["ok"]
    assert provider.model_name == "b"


def test_never_jumps_after_the_first_chunk():
    spare = Step("b", ["other"])

    with pytest.raises(RuntimeError):
        run(Step("a", ["half"], error=RuntimeError("cut")), spare)

    assert spare.calls == 0


def test_the_last_step_is_not_cut_by_the_first_chunk_timeout():
    _, chunks = run(Step("a", ["slow"], delay=0.1), timeout=0.01)

    assert chunks == ["slow"]


def test_raises_the_error_of_the_last_step():
    with pytest.raises(RuntimeError, match="second"):
        run(Step("a", error=RuntimeError("first")), Step("b", error=RuntimeError("second")))


def test_an_empty_chain_answer_is_an_error():
    with pytest.raises(LLMProviderError):
        run(Step("a"), Step("b"))


def test_chain_is_used_only_without_an_explicit_choice(client, fake_llm, monkeypatch):
    monkeypatch.setattr(settings, "REVIEW_FALLBACKS", ["nope:x", "openrouter:vendor/model:free"])

    default = client.post("/api/review", json={"code": "x = 1"})
    chosen = client.post("/api/review", json={"code": "x = 2", "provider": "gemini"})

    assert '"provider":"openrouter","model":"vendor/model:free"' in default.text
    assert '"provider":"gemini"' in chosen.text


def test_repeating_a_request_does_not_call_the_chain_again(client, fake_llm, monkeypatch):
    monkeypatch.setattr(settings, "REVIEW_FALLBACKS", ["gemini:one", "openrouter:two"])

    client.post("/api/review", json={"code": "x = 1"})
    client.post("/api/review", json={"code": "x = 1"})

    assert len(fake_llm.calls) == 1


@pytest.mark.parametrize("entry", ["gemini", "gemini:", ":model"])
def test_fallbacks_must_be_pairs(entry):
    with pytest.raises(ValidationError):
        Settings(REVIEW_FALLBACKS=entry)


class StatusError(Exception):
    def __init__(self, status_code):
        super().__init__("account details")
        self.status_code = status_code


@pytest.mark.parametrize(
    ("status", "expected"),
    [(429, "rate limit"), (402, "balance"), (401, "credentials"), (403, "credentials"), (500, "request failed")],
)
def test_error_messages_are_specific_and_leak_nothing(status, expected):
    wrapped = RuntimeError("account details")
    wrapped.__cause__ = StatusError(status)

    for exc in (StatusError(status), wrapped):
        message = public_error_message(exc)
        assert expected in message
        assert "account details" not in message
