from __future__ import annotations

import structlog
from abc import abstractmethod
from collections.abc import AsyncIterator
from typing import TYPE_CHECKING

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import HumanMessage, SystemMessage
from langchain_core.messages.ai import UsageMetadata, add_usage

from app.domain.exceptions import TruncatedResponseError
from app.domain.interfaces import LLMProvider

logger = structlog.get_logger(__name__)

# finish_reason when the output limit is hit: "length" (OpenAI, DeepSeek,
# Ollama) or "MAX_TOKENS" (Gemini).
_TRUNCATED_REASONS = {"length", "max_tokens"}

if TYPE_CHECKING:
    from langchain_core.messages import BaseMessage


class BaseLLMProvider(LLMProvider):
    """Common logic for all LangChain-based LLM providers.

    Subclasses must define _MODEL, _PROVIDER, and _build_chat_model().
    """

    _MODEL: str
    _PROVIDER: str

    def __init__(
        self,
        api_key: str,
        model: str | None = None,
        temperature: float = 0.3,
        max_tokens: int | None = None,
        base_url: str | None = None,
        timeout: float = 120.0,
        max_retries: int = 1,
    ) -> None:
        self._api_key = api_key
        self._model_override = model
        self._temperature = temperature
        self._max_tokens = max_tokens
        self._base_url = base_url
        self._timeout = timeout
        self._max_retries = max_retries

    @abstractmethod
    def _build_chat_model(self) -> BaseChatModel:
        """Create and configure the provider-specific LangChain chat model."""

    @property
    def model_name(self) -> str:
        return self._model_override or self._MODEL

    @property
    def provider_name(self) -> str:
        return self._PROVIDER

    def _build_messages(
        self, system_prompt: str, user_message: str
    ) -> list[BaseMessage]:
        return [
            SystemMessage(content=system_prompt),
            HumanMessage(content=user_message),
        ]

    async def stream(self, system_prompt: str, user_message: str) -> AsyncIterator[str]:
        model = self._build_chat_model()
        messages = self._build_messages(system_prompt, user_message)
        usage: UsageMetadata | None = None
        truncated = False
        try:
            async for chunk in model.astream(messages):
                # Gemini sends the usage in parts, one per chunk: add them up.
                if chunk_usage := getattr(chunk, "usage_metadata", None):
                    usage = add_usage(usage, chunk_usage)
                reason = chunk.response_metadata.get("finish_reason")
                if str(reason).lower() in _TRUNCATED_REASONS:
                    truncated = True
                if chunk.text:
                    yield str(chunk.text)
        finally:
            # Tokens are spent even if the answer fails halfway.
            if usage:
                logger.info(
                    "llm_tokens",
                    provider=self.provider_name,
                    model=self.model_name,
                    usage=usage,
                )
        if truncated:
            raise TruncatedResponseError(
                "The review was cut off at the output token limit and was not saved"
            )
