"""What the client is told when a provider call fails. Details stay in the log."""

from __future__ import annotations


def _status_code(exc: BaseException | None) -> int | None:
    """HTTP status of a provider error.

    OpenAI-style errors carry status_code; Google's carry code, sometimes only
    on the exception that caused the one we receive.
    """
    for _ in range(5):
        if exc is None:
            break
        for name in ("status_code", "code"):
            value = getattr(exc, name, None)
            if isinstance(value, int):
                return value
        exc = exc.__cause__
    return None


def public_error_message(exc: Exception) -> str:
    """A message safe to show: the provider's own can reveal account details."""
    status = _status_code(exc)
    if status in (402, 429):
        return "The LLM provider's quota, balance or rate limit was reached, try again later"
    if status in (401, 403):
        return "The LLM provider rejected the server's credentials"
    return "The LLM provider request failed"
