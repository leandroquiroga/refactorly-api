from __future__ import annotations

from collections.abc import AsyncGenerator

import structlog
from fastapi import Request

from app.api.schemas import ReviewResponse
from app.application import ReviewService
from app.domain import (
    CodeReview,
    LLMProviderError,
    ProviderSelectionError,
    ReviewRequest,
)

logger = structlog.get_logger(__name__)


async def stream_review(
    request: Request,
    body: ReviewRequest,
    service: ReviewService,
    user_id: str,
) -> AsyncGenerator[dict[str, str], None]:
    try:
        # A disconnect only stops the sending: the service finishes and saves
        # the review, which then shows up in the history.
        async for item in service.review_stream(body, user_id):
            if await request.is_disconnected():
                logger.info("client_disconnected", path="/api/review")
                return
            if isinstance(item, CodeReview):
                # The stored review: carries the annotated code and its id.
                data = ReviewResponse.from_entry(item).model_dump_json()
                yield {"event": "done", "data": data}
            else:
                yield {"event": "chunk", "data": item}
    except (LLMProviderError, ProviderSelectionError) as exc:
        yield {"event": "error", "data": str(exc)}
    except Exception:
        # E.g. the database is down. Details go to the log, not to the client.
        logger.exception("review_stream_failed")
        yield {"event": "error", "data": "Internal error, the review was not saved"}
