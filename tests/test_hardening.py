from __future__ import annotations

import asyncio
import io
import json
import logging
import os
import re
import sqlite3
from uuid import uuid4

import pytest
import structlog

from app.api.limiter import limiter
from app.config import settings
from app.domain import CodeReview
from app.infrastructure.database.postgres import PostgresReviewRepository
from app.infrastructure.database.sqlite import SQLiteReviewRepository
from app.infrastructure.llm.factory_provider import LLMProviderFactory


def test_chunked_body_over_the_limit_is_rejected(client, fake_llm):
    def body():
        yield json.dumps({"code": "x", "model": "a" * 200_000}).encode()

    response = client.post(
        "/api/review", content=body(), headers={"content-type": "application/json"}
    )

    assert response.status_code == 413
    assert fake_llm.calls == []


def test_provider_errors_are_not_sent_to_the_client(client, monkeypatch):
    class Broken:
        async def astream(self, messages):
            raise RuntimeError("401 key sk-secret org-123")
            yield

    for provider in LLMProviderFactory.PROVIDER_MAP.values():
        monkeypatch.setattr(provider, "_build_chat_model", lambda self: Broken())

    response = client.post("/api/review", json={"code": "x"})

    assert "The LLM provider request failed" in response.text
    assert "sk-secret" not in response.text


def test_database_failure_ends_in_an_error_event(client, monkeypatch):
    client.get("/api/review/history")

    async def fail(*args, **kwargs):
        raise OSError("disk detail")

    monkeypatch.setattr(client.app.state.resources.repository, "save", fail)

    response = client.post("/api/review", json={"code": "x"})

    assert "event: error" in response.text
    assert "disk detail" not in response.text


def test_database_without_users_is_migrated(tmp_path):
    path = tmp_path / "old.db"
    with sqlite3.connect(path) as db:
        db.execute(
            "CREATE TABLE reviews (id TEXT PRIMARY KEY, original_code TEXT NOT NULL, "
            "language TEXT, annotated_code TEXT NOT NULL, explanation TEXT NOT NULL, "
            "provider TEXT NOT NULL, model TEXT NOT NULL, created_at TEXT NOT NULL)"
        )
        db.execute(
            "INSERT INTO reviews VALUES (?, 'c', NULL, 'a', 'e', 'google', 'm', "
            "'2026-01-01T00:00:00+00:00')",
            (str(uuid4()),),
        )

    [review] = asyncio.run(SQLiteReviewRepository(str(path)).get_page("local", 10, 0))

    assert (review.user_id, review.provider) == ("local", "gemini")


@pytest.mark.skipif(not os.getenv("TEST_POSTGRES_URL"), reason="TEST_POSTGRES_URL not set")
def test_postgres_repository():
    async def scenario():
        repository = PostgresReviewRepository(os.environ["TEST_POSTGRES_URL"])
        owner = f"user-{uuid4()}"
        review = CodeReview(
            user_id=owner, original_code="c", annotated_code="a",
            explanation="ñ", provider="gemini", model="m",
        )
        try:
            await repository.save(review)
            review_id = str(review.id)
            assert await repository.get_page(owner, 10, 0) == [review]
            assert await repository.get_page("someone-else", 10, 0) == []
            assert await repository.get_by_id(review_id, "someone-else") is None
            assert await repository.delete(review_id, "someone-else") is False
            assert await repository.get_by_id(review_id, owner) == review
            assert await repository.delete(review_id, owner) is True
            assert await repository.get_by_id(review_id, owner) is None
        finally:
            await repository.close()

    asyncio.run(scenario())


def test_rate_limit_answers_429(client):
    limiter.reset()  # the counters are shared by the whole test run
    limit = int(settings.HISTORY_RATE_LIMIT.split("/")[0])
    try:
        statuses = [
            client.get("/api/review/history").status_code for _ in range(limit + 1)
        ]
    finally:
        limiter.reset()

    assert statuses == [200] * limit + [429]


def test_every_log_line_of_a_request_has_its_id_and_time(client, monkeypatch):
    root = logging.getLogger()
    [handler] = [
        h for h in root.handlers
        if isinstance(h.formatter, structlog.stdlib.ProcessorFormatter)
    ]
    output = io.StringIO()
    monkeypatch.setattr(handler, "stream", output)
    monkeypatch.setattr(root, "level", logging.INFO)
    root.manager._clear_cache()

    client.get("/api/review/history")

    root.manager._clear_cache()
    lines = re.sub(r"\x1b\[[0-9;]*m", "", output.getvalue()).splitlines()
    ours = [line for line in lines if "request_started" in line or "request_finished" in line]
    assert len(ours) == 2
    for line in ours:
        assert "request_id=" in line
        assert re.search(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}", line)
