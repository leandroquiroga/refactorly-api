from __future__ import annotations

from pydantic import SecretStr

from langchain_openai import ChatOpenAI
from app.infrastructure.llm.base_provider import BaseLLMProvider


OPENROUTER_URL = "https://openrouter.ai/api/v1"

class OpenRouterProvider(BaseLLMProvider): 
    """LLM provider for OpenRouter, an OpenAI-compatible gateway to many models."""
    
    _MODEL = "nvidia/nemotron-3.5-lightning:free"
    _PROVIDER = "openrouter"
    
    
    def _build_chat_model(self) -> ChatOpenAI:
        return ChatOpenAI(
            api_key=SecretStr(self._api_key),
            base_url=OPENROUTER_URL,
            model=self.model_name,
            temperature=self._temperature,
            max_completion_tokens=self._max_tokens,
            timeout=self._timeout,
            stream_chunk_timeout=self._timeout,
            max_retries=self._max_retries,
            stream_usage=True,
            # Reasoning tokens count against max_tokens and can cut the review.
            extra_body={"reasoning": {"enabled": False}},
        )