from __future__ import annotations

from typing import Any
from urllib.parse import urlparse

from pydantic import SecretStr

from langchain_deepseek import ChatDeepSeek
from app.infrastructure.llm.base_provider import BaseLLMProvider


OFFICIAL_API_HOST = "api.deepseek.com"


def is_official_api(base_url: str | None) -> bool:
    """True for DeepSeek's own API, False for a local or third-party server."""
    return base_url is None or urlparse(base_url).hostname == OFFICIAL_API_HOST


class DeepSeekProvider(BaseLLMProvider):
    """LLM provider for DeepSeek models: official API or an OpenAI-compatible
    local server such as Ollama, selected by base_url.
    """

    _MODEL = "deepseek-flash"
    _PROVIDER = "deepseek"

    def _build_chat_model(self) -> ChatDeepSeek:
        extra: dict[str, Any] = {}
        if self._base_url:
            extra["api_base"] = self._base_url
        if is_official_api(self._base_url):
            # Thinking is on by default: it ignores temperature and costs more.
            extra["extra_body"] = {"thinking": {"type": "disabled"}}

        return ChatDeepSeek(
            # Local servers ignore the key, but the client requires a value.
            api_key=SecretStr(self._api_key or "local"),
            model=self.model_name,
            temperature=self._temperature,
            max_tokens=self._max_tokens,
            timeout=self._timeout,
            stream_chunk_timeout=self._timeout,
            max_retries=self._max_retries,
            # Off by default on custom URLs; needed to log token usage.
            stream_usage=True,
            **extra,
        )
