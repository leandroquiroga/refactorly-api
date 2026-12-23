from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone

from app.domain import CacheProvider, CodeReview


class MemoryCache(CacheProvider):
    """TTL-based in-memory cache backed by a dict
    Entries older than ttl_seconds are evicted on access
    Holds at most max_entries: the oldest one is dropped first
    Set ttl_seconds=0 to disable caching
    """

    def __init__(self, ttl_seconds: int = 900, max_entries: int = 500) -> None:
        self._ttl = ttl_seconds
        self._max_entries = max_entries
        self._store: dict[str, tuple[CodeReview, datetime]] = {}

    async def get(self, key: str) -> CodeReview | None:
        if key not in self._store:
            return None

        review, timestamp = self._store[key]
        age = (datetime.now(timezone.utc) - timestamp).total_seconds()

        if age > self._ttl:
            del self._store[key]
            return None
        return review

    async def set(self, key: str, review: CodeReview) -> None:
        if self._ttl <= 0:
            return
        # Reinsert, so that the dict stays ordered from oldest to newest.
        self._store.pop(key, None)
        self._store[key] = (review, datetime.now(timezone.utc))
        while len(self._store) > self._max_entries:
            del self._store[next(iter(self._store))]

    def make_key(
        self,
        user_id: str,
        code: str,
        language: str | None,
        response_language: str,
        provider_name: str,
        model_name: str,
    ) -> str:
        # JSON, not "a:b:c": separators inside a value cannot collide.
        raw = json.dumps(
            [user_id, code, language or "", response_language, provider_name, model_name]
        )
        return hashlib.sha256(raw.encode()).hexdigest()
