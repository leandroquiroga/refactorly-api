from __future__ import annotations

class RefactorlyError(Exception):
    """Base exception for all domain errors
    
    All Custom exceptions inherit from here, allowing callers to 
    catch any domain error with a single except RefactorlyError
    """
    
class ProviderSelectionError(RefactorlyError):
    """The requested provider or model cannot be used

    Unknown provider, missing API key or a model outside the allowed list.
    The message is safe to show to the client.
    """

class ReviewNotFoundError(RefactorlyError):
    """Raised when a review is not found in the repository"""
    
    
class LLMProviderError(RefactorlyError):
    """Raised when an error occurs with the LLM provider
    
    Wraps underlying provider exceptions (rate limits, auth errors, etc)
    into a single domain exception
    """


class AuthError(RefactorlyError):
    """Authentication failed. The message is safe to show to the client."""

    def __init__(self, message: str, status_code: int = 401) -> None:
        super().__init__(message)
        self.status_code = status_code


class TruncatedResponseError(LLMProviderError):
    """Raised when the model stops because it reached the output token limit"""
