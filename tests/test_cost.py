"""Cost: shared calls, reviews that survive a disconnect, token usage and limits."""

from __future__ import annotations

import asyncio

import pytest
from langchain_core.messages import AIMessageChunk

from app.application import ResponseParser, ReviewService
from app.domain import CodeReview, LLMProvider, LLMProviderError, ReviewRequest
from app.infrastructure import MemoryCache, SQLiteReviewRepository
from app.infrastructure.llm import base_provider
from app.infrastructure.llm.factory_provider import LLMProviderFactory

REQUEST = ReviewRequest(code="x = 1")


class GatedProvider(LLMProvider):
    """Sends a first chunk, then waits until the test opens the gate."""

    provider_name = "fake"
    model_name = "fake-model"

    def __init__(self) -> None:
        self.calls = 0
        self.error: Exception | None = None
        self.gate = asyncio.Event()

    async def stream(self, system_prompt, user_message):
        self.calls += 1
        yield "first "
        await self.gate.wait()
        if self.error:
            raise self.error
        yield "second"


def make_service(tmp_path, provider) -> ReviewService:
    return ReviewService(
        provider_factory=lambda name, model: provider,
        repository=SQLiteReviewRepository(db_path=str(tmp_path / "reviews.db")),
        parser=ResponseParser(),
        cache=MemoryCache(),
    )


async def collect(stream) -> list:
    return [item async for item in stream]


def test_identical_concurrent_requests_make_one_call(tmp_path):
    async def scenario():
        provider = GatedProvider()
        service = make_service(tmp_path, provider)
        early = service.review_stream(REQUEST, "ana")
        assert await anext(early) == "first "

        late = asyncio.create_task(collect(service.review_stream(REQUEST, "ana")))
        rest = asyncio.create_task(collect(early))
        await asyncio.sleep(0.05)
        provider.gate.set()
        early_items, late_items = await rest, await late

        assert provider.calls == 1
        # The late one also gets the chunk produced before it joined.
        assert late_items[:2] == ["first ", "second"]
        assert early_items[-1].id == late_items[-1].id
        assert len(await service.get_history("ana", 10, 0)) == 1

    asyncio.run(scenario())


def test_other_users_do_not_share_the_call(tmp_path):
    async def scenario():
        provider = GatedProvider()
        provider.gate.set()
        service = make_service(tmp_path, provider)
        await asyncio.gather(
            collect(service.review_stream(REQUEST, "ana")),
            collect(service.review_stream(REQUEST, "bob")),
        )

        assert provider.calls == 2

    asyncio.run(scenario())


def test_review_is_saved_when_the_client_leaves(tmp_path):
    async def scenario():
        provider = GatedProvider()
        service = make_service(tmp_path, provider)
        stream = service.review_stream(REQUEST, "ana")
        await anext(stream)
        await stream.aclose()  # the client disconnects
        provider.gate.set()

        # Asking again joins the same generation or reads the cache.
        items = await collect(service.review_stream(REQUEST, "ana"))
        assert isinstance(items[-1], CodeReview)
        assert items[-1].explanation == "first second"
        assert provider.calls == 1
        assert len(await service.get_history("ana", 10, 0)) == 1

    asyncio.run(scenario())


def test_a_failure_reaches_every_follower_and_is_not_kept(tmp_path):
    async def scenario():
        provider = GatedProvider()
        provider.error = RuntimeError("boom")
        service = make_service(tmp_path, provider)
        followers = [
            asyncio.create_task(collect(service.review_stream(REQUEST, "ana")))
            for _ in range(2)
        ]
        await asyncio.sleep(0.05)
        provider.gate.set()
        results = await asyncio.gather(*followers, return_exceptions=True)

        assert all(isinstance(r, LLMProviderError) for r in results)
        assert provider.calls == 1
        provider.error = None
        await collect(service.review_stream(REQUEST, "ana"))
        assert provider.calls == 2

    asyncio.run(scenario())


def test_shutdown_stops_running_reviews(tmp_path):
    async def scenario():
        provider = GatedProvider()
        service = make_service(tmp_path, provider)
        stream = service.review_stream(REQUEST, "ana")
        await anext(stream)
        await service.close()

        with pytest.raises(LLMProviderError):
            await collect(stream)
        assert await service.get_history("ana", 10, 0) == []

    asyncio.run(scenario())


class RecordingLogger:
    def __init__(self) -> None:
        self.events: list[tuple[str, dict]] = []

    def info(self, event, **fields):
        self.events.append((event, fields))


def usage_chunk(text, input_tokens, output_tokens):
    return AIMessageChunk(
        content=text,
        usage_metadata={
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "total_tokens": input_tokens + output_tokens,
        },
    )


def logged_usage(monkeypatch, fake_llm, chunks) -> dict:
    logger = RecordingLogger()
    monkeypatch.setattr(base_provider, "logger", logger)
    fake_llm.chunks = chunks
    provider = LLMProviderFactory.create("gemini", api_key="k")
    try:
        asyncio.run(collect(provider.stream("system", "user")))
    except RuntimeError:
        pass
    [(event, fields)] = logger.events
    assert event == "llm_tokens"
    return fields["usage"]


def test_token_usage_adds_every_chunk(monkeypatch, fake_llm):
    """Gemini sends per-chunk differences; the last one is often zero."""
    chunks = [usage_chunk("a", 100, 5), usage_chunk("b", 0, 7), usage_chunk("", 0, 0)]

    usage = logged_usage(monkeypatch, fake_llm, chunks)

    assert usage["input_tokens"] == 100
    assert usage["output_tokens"] == 12
    assert usage["total_tokens"] == 112


def test_token_usage_is_logged_when_the_stream_fails(monkeypatch, fake_llm):
    class Failing(AIMessageChunk):
        @property
        def text(self):
            raise RuntimeError("connection lost")

    chunks = [usage_chunk("a", 100, 5), Failing(content="b")]

    assert logged_usage(monkeypatch, fake_llm, chunks)["total_tokens"] == 105


def build(name, **limits):
    base_url = "http://localhost:11434/v1" if name == "deepseek" else None
    provider = LLMProviderFactory.create(name, api_key="k", base_url=base_url, **limits)
    return provider._build_chat_model()


@pytest.mark.parametrize("name", ["openai", "deepseek"])
def test_timeout_and_retries_reach_openai_clients(name):
    model = build(name, timeout=33, max_retries=2)

    assert model.request_timeout == 33
    assert model.stream_chunk_timeout == 33
    assert model.max_retries == 2


@pytest.mark.parametrize("retries", [0, 2])
def test_gemini_counts_attempts_not_retries(retries):
    model = build("gemini", timeout=33, max_retries=retries)

    assert model.timeout == 33
    assert model.max_retries == retries + 1


def test_cache_drops_the_oldest_entry_when_full():
    async def scenario():
        cache = MemoryCache(max_entries=2)
        review = CodeReview(
            user_id="ana", original_code="x", annotated_code="x",
            explanation="e", provider="fake", model="fake",
        )
        await cache.set("a", review)
        await cache.set("b", review)
        await cache.set("a", review)  # "b" is now the oldest
        await cache.set("c", review)

        assert await cache.get("b") is None
        assert await cache.get("a") and await cache.get("c")

    asyncio.run(scenario())
