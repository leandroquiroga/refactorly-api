from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator

import structlog

from app.domain import LLMProvider, LLMProviderError

logger = structlog.get_logger(__name__)


class FallbackLLMProvider(LLMProvider):
    """Tries several providers in order until one starts answering.

    It is an LLMProvider too, so the review service does not know about it.
    Its names are those of the first step until the stream starts (the cache
    key uses them), and afterwards those of the step that answered.
    """

    def __init__(self, steps: list[LLMProvider], first_chunk_timeout: float = 30.0) -> None:
        self._steps = steps
        self._first_chunk_timeout = first_chunk_timeout
        self._current = steps[0]

    @property
    def provider_name(self) -> str:
        return self._current.provider_name

    @property
    def model_name(self) -> str:
        return self._current.model_name

    async def stream(self, system_prompt: str, user_message: str) -> AsyncIterator[str]:
        for number, step in enumerate(self._steps, start=1):
            self._current = step
            last = number == len(self._steps)
            started = False
            try:
                chunks = step.stream(system_prompt, user_message)
                # The last step has nowhere to go: only its own timeout applies.
                async with asyncio.timeout(None if last else self._first_chunk_timeout):
                    first = await anext(chunks, None)
                if first is None:
                    raise LLMProviderError("The model returned an empty answer")
                started = True
                yield first
                async for chunk in chunks:
                    yield chunk
                return
            except Exception as exc:
                # Once text was sent, another model would mix two answers.
                if started or last:
                    raise
                logger.warning(
                    "llm_fallback",
                    failed_provider=step.provider_name,
                    failed_model=step.model_name,
                    # A timeout has no message.
                    error=(str(exc) or type(exc).__name__)[:200],
                )
