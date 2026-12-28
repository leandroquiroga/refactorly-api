from __future__ import annotations

from typing import Any

from langchain_google_genai import ChatGoogleGenerativeAI

from app.infrastructure.llm.base_provider import BaseLLMProvider


class GeminiProvider(BaseLLMProvider):
    """LLM provider backed by Google's Gemini API via LangChain."""

    _MODEL = "gemini-3.5-flash-lite"
    _PROVIDER = "gemini"

    def _build_chat_model(self) -> ChatGoogleGenerativeAI:
        extra: dict[str, Any] = {}
        # Gemini 3+ keeps the library's default temperature (1.0).
        if self.model_name.startswith(("gemini-1.", "gemini-2.")):
            extra["temperature"] = self._temperature

        return ChatGoogleGenerativeAI(
            api_key=self._api_key,
            model=self.model_name,
            max_tokens=self._max_tokens,
            timeout=self._timeout,
            # Here it means total attempts, and 0 would mean the SDK default (5).
            max_retries=self._max_retries + 1,
            **extra,
        )