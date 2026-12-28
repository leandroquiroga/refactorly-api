from __future__ import annotations
from typing import Literal
from datetime import datetime, timezone
from uuid import UUID, uuid4
from pydantic import BaseModel, Field, field_validator

MAX_CODE_LENGTH = 32_000

class CodeReview(BaseModel):
    """Persisted review entity. Represents a completed code review"""
    
    id: UUID = Field(default_factory=uuid4)
    user_id: str
    original_code: str
    language: str | None = None
    annotated_code: str
    explanation: str
    provider: str
    model: str
    created_at: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc)
    )
    
    
class ReviewRequest(BaseModel):
    """Incoming review request from the API"""
    
    code: str = Field(..., min_length=1, max_length=MAX_CODE_LENGTH)
    # Restricted because it is sent to the model as part of the instructions.
    language: str | None = Field(
        default=None,
        max_length=30,
        pattern=r"^[A-Za-z0-9+#. -]*$",
        description="Programming language of the code (auto-detected if omitted)"
    )
    response_language: Literal["es", "en"] = "es"
    provider: str | None = Field(default=None, description="LLM Provider ('openai' | 'gemini' | 'deepseek' | 'openrouter'). Default to DEFAULT_PROVIDER")
    model: str | None = Field(default=None, description="LLM model name. Must be in the provider's <PROVIDER>_MODELS; default is the first one")
    
    @field_validator("code")
    @classmethod
    def code_must_not_be_blank(cls, v:str) -> str:
        if not v.strip():
            raise ValueError("code must not be blank")
        lines = v.replace("\r\n", "\n").replace("\r", "\n").split("\n")
        # Drop surrounding blank lines only: indentation is part of the code.
        while not lines[0].strip():
            lines.pop(0)
        return "\n".join(lines).rstrip()

    @field_validator("language")
    @classmethod
    def blank_language_is_none(cls, v: str | None) -> str | None:
        return (v or "").strip() or None


class AuthUser(BaseModel):
    """The authenticated caller. Reviews belong to its id."""

    id: str
    email: str | None = None


class AuthSession(BaseModel):
    """Tokens returned to the frontend after logging in."""

    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    expires_in: int
    user: AuthUser
