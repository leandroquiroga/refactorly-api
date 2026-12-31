from __future__ import annotations

import asyncio
from uuid import UUID

import asyncpg

from app.domain import CodeReview, ReviewRepository

# Row level security with no policies: Supabase's public Data API cannot read
# the table. This backend connects as the owner, which is not affected.
_SCHEMA = """
CREATE TABLE IF NOT EXISTS reviews (
    id UUID PRIMARY KEY,
    user_id TEXT NOT NULL,
    original_code TEXT NOT NULL,
    language TEXT,
    annotated_code TEXT NOT NULL,
    explanation TEXT NOT NULL,
    provider TEXT NOT NULL,
    model TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL
);
CREATE INDEX IF NOT EXISTS reviews_user_created_idx
    ON reviews (user_id, created_at DESC);
ALTER TABLE reviews ENABLE ROW LEVEL SECURITY;
"""


class PostgresReviewRepository(ReviewRepository):
    """Review repository on Postgres (Supabase or any other server)."""

    def __init__(self, dsn: str) -> None:
        self._dsn = dsn
        self._pool: asyncpg.Pool | None = None
        self._lock = asyncio.Lock()

    async def _get_pool(self) -> asyncpg.Pool:
        async with self._lock:
            if self._pool is None:
                # statement_cache_size=0: required by transaction-mode poolers.
                pool = await asyncpg.create_pool(
                    self._dsn, min_size=1, max_size=5, statement_cache_size=0
                )
                async with pool.acquire() as connection:
                    await connection.execute(_SCHEMA)
                self._pool = pool
        return self._pool

    async def save(self, review: CodeReview) -> CodeReview:
        pool = await self._get_pool()
        await pool.execute(
            """
            INSERT INTO reviews (id, user_id, original_code, language,
                annotated_code, explanation, provider, model, created_at)
            VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9)
            """,
            review.id,
            review.user_id,
            review.original_code,
            review.language,
            review.annotated_code,
            review.explanation,
            review.provider,
            review.model,
            review.created_at,
        )
        return review

    async def get_page(self, user_id: str, limit: int, offset: int) -> list[CodeReview]:
        pool = await self._get_pool()
        rows = await pool.fetch(
            "SELECT * FROM reviews WHERE user_id = $1 "
            "ORDER BY created_at DESC, id LIMIT $2 OFFSET $3",
            user_id,
            limit,
            offset,
        )
        return [CodeReview(**dict(row)) for row in rows]

    async def get_by_id(self, review_id: str, user_id: str) -> CodeReview | None:
        pool = await self._get_pool()
        row = await pool.fetchrow(
            "SELECT * FROM reviews WHERE id = $1 AND user_id = $2",
            UUID(review_id),
            user_id,
        )
        return CodeReview(**dict(row)) if row else None

    async def delete(self, review_id: str, user_id: str) -> bool:
        pool = await self._get_pool()
        result = await pool.execute(
            "DELETE FROM reviews WHERE id = $1 AND user_id = $2",
            UUID(review_id),
            user_id,
        )
        return result != "DELETE 0"

    async def close(self) -> None:
        if self._pool is not None:
            await self._pool.close()
            self._pool = None
