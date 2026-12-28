from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sse_starlette import EventSourceResponse
from uuid import UUID

from app.application import ReviewService
from app.config import settings
from app.domain import (AuthUser, ReviewNotFoundError, ReviewRequest)
from app.api.dependencies import get_review_service
from app.api.security import get_current_user
from app.api.streaming import stream_review
from app.api.limiter import limiter
from app.api.schemas import ReviewResponse

router = APIRouter(prefix="/api/review", tags=["review"])

@router.post("")
@limiter.limit(settings.REVIEW_RATE_LIMIT)
async def review(request: Request, body: ReviewRequest, user: AuthUser = Depends(get_current_user), service: ReviewService = Depends(get_review_service)) -> EventSourceResponse:
    """Submit code for review. Returns SSE stream with LLM chunks"""
    return EventSourceResponse(stream_review(request, body, service, user.id))


@router.get("/history", response_model=list[ReviewResponse])
@limiter.limit(settings.HISTORY_RATE_LIMIT)
async def get_history(
    request: Request,
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0, le=100_000),
    user: AuthUser = Depends(get_current_user),
    service: ReviewService = Depends(get_review_service),
) -> list[ReviewResponse]:
    """The user's past reviews, most recent first"""
    reviews = await service.get_history(user.id, limit, offset)
    return [ReviewResponse.from_entry(r) for r in reviews]

@router.get("/{review_id}", response_model=ReviewResponse)
@limiter.limit(settings.HISTORY_RATE_LIMIT)
async def get_review(request: Request, review_id: UUID, user: AuthUser = Depends(get_current_user), service: ReviewService = Depends(get_review_service)) -> ReviewResponse:
    """Get a single review by ID"""
    try:
        return ReviewResponse.from_entry(await service.get_review(str(review_id), user.id))
    except ReviewNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))

@router.delete("/{review_id}")
@limiter.limit(settings.HISTORY_RATE_LIMIT)
async def delete_review(request: Request, review_id: UUID, user: AuthUser = Depends(get_current_user), service: ReviewService = Depends(get_review_service)) -> dict[str, str]:
    """Delete a review by ID"""
    deleted = await service.delete_review(str(review_id), user.id)
    if not deleted:
        raise HTTPException(status_code=404, detail=f"Review with id '{review_id}' not found")
    return {"message": "Review deleted"}
