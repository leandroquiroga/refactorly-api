from __future__ import annotations
from abc import ABC, abstractmethod
from collections.abc import AsyncIterator
from app.domain.models import AuthSession, AuthUser, CodeReview


class LLMProvider(ABC):
    """Abstract interfaces for LLM communication

    Implementations send prompts to specific provider (OpenAI, Gemini, Deepseek, etc)
    and return generated text
    """

    @property
    @abstractmethod
    def model_name(self) -> str:
        """Identifier of the specific model (e.g, 'gpt-4o', 'gemini-2.0-flash', 'deepseek-v4-pro')"""

    @abstractmethod
    def stream(self, system_prompt: str, user_message: str) -> AsyncIterator[str]:
        """Send a prompt and yield response chunks as they arrive.

        Used for Server-Sent Events streaming to the frontend.
        Raises TruncatedResponseError after the last chunk if the answer was cut.
        """

    @property
    @abstractmethod
    def provider_name(self) -> str:
        """Provider identifier (e.g. 'openai', 'google', 'deepseek')"""


class ReviewRepository(ABC):
    """Abstract interface for review persistence

    Every read and delete is scoped to the owner: another user's review behaves
    as if it did not exist.
    """

    @abstractmethod
    async def save(self, review: CodeReview) -> CodeReview:
        """Persist a new review and return it with any generated fields"""

    @abstractmethod
    async def get_page(self, user_id: str, limit: int, offset: int) -> list[CodeReview]:
        """The user's reviews, most recent first"""

    @abstractmethod
    async def get_by_id(self, review_id: str, user_id: str) -> CodeReview | None:
        """Retrieve one of the user's reviews by its ID"""

    @abstractmethod
    async def delete(self, review_id: str, user_id: str) -> bool:
        """Delete one of the user's reviews. False if not found"""

    async def close(self) -> None:
        """Release connections, if the implementation holds any."""


class TokenVerifier(ABC):
    @abstractmethod
    async def verify(self, access_token: str) -> AuthUser:
        """Return the token's user, or raise AuthError"""


class AuthProvider(ABC):
    """Account operations delegated to an identity service"""

    @abstractmethod
    async def sign_up(self, email: str, password: str) -> AuthSession | None:
        """Create an account. None means the email must be confirmed first"""

    @abstractmethod
    async def sign_in(self, email: str, password: str) -> AuthSession:
        """Exchange credentials for tokens"""

    @abstractmethod
    async def refresh(self, refresh_token: str) -> AuthSession:
        """Exchange a refresh token for new tokens"""

    @abstractmethod
    async def sign_out(self, access_token: str) -> None:
        """Revoke the session's refresh tokens"""


class CacheProvider(ABC):
    """Abstract interface for response caching.

    Implementations store and retrieve CodeReview entities to avoid
    redundant LLM calls for identical input.
    """

    @abstractmethod
    async def get(self, key: str) -> CodeReview | None:
        """Retrieve a cached review, or None if not found or expired."""

    @abstractmethod
    async def set(self, key: str, review: CodeReview) -> None:
        """Store a review in the cache."""

    @abstractmethod
    def make_key(
        self,
        user_id: str,
        code: str,
        language: str | None,
        response_language: str,
        provider_name: str,
        model_name: str,
    ) -> str:
        """Generate a deterministic cache key from code and language."""
