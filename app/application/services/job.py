from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator

from app.domain import CodeReview


class ReviewJob:
    """One review being generated, followed by any number of clients.

    The generation runs on its own task, so it does not depend on the client
    that started it: whoever joins late first receives the chunks already
    produced, and a client that leaves does not stop it.
    """

    def __init__(self) -> None:
        self._chunks: list[str] = []
        self._review: CodeReview | None = None
        self._error: Exception | None = None
        self._changed = asyncio.Event()

    def publish(self, chunk: str) -> None:
        self._chunks.append(chunk)
        self._notify()

    def finish(self, review: CodeReview) -> None:
        self._review = review
        self._notify()

    def fail(self, error: Exception) -> None:
        self._error = error
        self._notify()

    async def follow(self) -> AsyncIterator[str | CodeReview]:
        """Yield every chunk, then the CodeReview, or raise the job's error."""
        sent = 0
        while True:
            while sent < len(self._chunks):
                yield self._chunks[sent]
                sent += 1
            if self._error is not None:
                raise self._error
            if self._review is not None:
                yield self._review
                return
            await self._changed.wait()

    def _notify(self) -> None:
        # A new event per change: each follower waits for the next one.
        self._changed.set()
        self._changed = asyncio.Event()
