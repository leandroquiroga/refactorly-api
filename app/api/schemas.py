"""Bodies that exist only in the HTTP contract.

ReviewRequest stays in the domain: it is the input of the review use case.
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, EmailStr, Field

from app.domain import AuthSession, CodeReview


class ReviewResponse(BaseModel):
    """A review as the client sees it."""

    id: UUID
    original_code: str
    language: str | None
    annotated_code: str
    explanation: str
    provider: str
    model: str
    created_at: datetime

    @classmethod
    def from_entry(cls, review: CodeReview) -> ReviewResponse:
        """Build an API response from a domain entity, without internal fields."""
        return cls(**review.model_dump(exclude={"user_id"}))


class ProviderInfo(BaseModel):
    name: str
    # The first one is the provider's default.
    models: list[str]


class ProvidersResponse(BaseModel):
    """What a client may send as provider and model."""

    default_provider: str
    providers: list[ProviderInfo]


class Credentials(BaseModel):
    email: EmailStr
    password: str = Field(..., min_length=8, max_length=72)


class SignUpResponse(BaseModel):
    status: Literal["signed_in", "confirmation_required"]
    session: AuthSession | None = None


class RefreshRequest(BaseModel):
    refresh_token: str = Field(..., min_length=1, max_length=4096)
