from __future__ import annotations
import json
from typing import Annotated, Any, Literal

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict


# NoDecode: these lists accept "a,b" in .env, not only JSON.
StrList = Annotated[list[str], NoDecode]


class Settings(BaseSettings):
    """Application settings loaded and validated from environment/.env file."""

    # API keys are optional: only the provider actually used needs one.
    OPENAI_API_KEY: str = Field(default="", description="OpenAI API Key")
    GEMINI_API_KEY: str = Field(default="", description="Gemini API Key")
    DEEPSEEK_API_KEY: str = Field(default="", description="DeepSeek API Key (not needed for a local server)")
    OPENROUTER_API_KEY: str = Field(default="", description="OpenRouter API Key")
    DEEPSEEK_BASE_URL: str = Field("https://api.deepseek.com", min_length=1, description="DeepSeek API or OpenAI-compatible local server (e.g. Ollama)")
    DEFAULT_PROVIDER: str = Field("gemini", min_length=1, description="Default LLM provider (openai | gemini | deepseek | openrouter)")

    # Allowed models per provider. The first one is that provider's default.
    OPENAI_MODELS: StrList = Field(default=["gpt-4o", "gpt-4o-mini"], min_length=1)
    GEMINI_MODELS: StrList = Field(default=["gemini-3.5-flash-lite"], min_length=1)
    DEEPSEEK_MODELS: StrList = Field(default=["deepseek-flash"], min_length=1)
    OPENROUTER_MODELS: StrList = Field(default=["nvidia/nemotron-3.5-lightning:free", "google/gemma-4-26b-a4b-it:free"], min_length=1)
    
    # Tried in order when a request names no provider: "provider:model,...".
    REVIEW_FALLBACKS: StrList = Field(default=[])
    FALLBACK_FIRST_CHUNK_SECONDS: int = Field(30, ge=1, le=600, description="Wait for a fallback step to start answering")

    LLM_TEMPERATURE: float = Field(0.3, ge=0.0, le=2.0, description="LLM temperature (0.0 to 2.0)")
    # For Gemini this limits the whole request; for OpenAI and DeepSeek, each
    # wait (connection, next chunk). Raise it for a slow local model.
    LLM_TIMEOUT_SECONDS: int = Field(120, ge=10, le=1800, description="Timeout of an LLM request")
    LLM_MAX_RETRIES: int = Field(1, ge=0, le=5, description="Retries after the first attempt")
    # Postgres (e.g. Supabase). Empty: SQLite file at DATABASE_PATH.
    DATABASE_URL: str = Field(default="", description="postgresql://user:password@host:port/db")
    DATABASE_PATH: str = Field("reviews.db", min_length=1, description="SQLite database file path")

    # Authentication. API_KEY is for your own scripts, never for a frontend.
    API_KEY: str = Field(default="", description="Static key sent as X-API-Key (min 32 chars)")
    SUPABASE_URL: str = Field(default="", description="https://<project-ref>.supabase.co")
    SUPABASE_PUBLISHABLE_KEY: str = Field(default="", description="sb_publishable_... key")
    SUPABASE_JWT_AUDIENCE: str = Field("authenticated", min_length=1)
    AUTH_RATE_LIMIT: str = Field("5/minute", min_length=1, description="Rate limit for /api/auth")

    DOCS_ENABLED: bool = Field(True, description="Serve /docs, /redoc and /openapi.json")
    RELOAD: bool = Field(False, description="Auto-reload in run.py (development only)")
    HOST: str = Field("127.0.0.1", min_length=1, description="Server host")
    PORT: int = Field(8000, ge=1, le=65535, description="Server port")
    CORS_ORIGINS: StrList = Field(default=["http://localhost:3000"], min_length=1, description="Allowed CORS origins (comma-separated)")
    LOG_LEVEL: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = Field("INFO", description="Logging level (DEBUG | INFO | WARNING | ERROR)")
    REVIEW_RATE_LIMIT: str = Field("5/minute", min_length=1, description="Rate limit for POST /api/review (e.g. '5/minute', '10/hour')")
    HISTORY_RATE_LIMIT: str = Field("30/minute", min_length=1, description="Rate limit for GET/DELETE endpoints")
    CACHE_TTL_SECONDS: int = Field(900, ge=0, description="Cache TTL in seconds for identical code reviews (0 disables caching)")
    MAX_BODY_SIZE: int = Field(100_000, ge=1024, description="Maximum request body size in bytes")
    MAX_TOKENS: int = Field(4096, ge=256, le=32768, description="Maximum number of output tokens per review")

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        # Leftover variables (e.g. the old DEFAULT_MODEL) must not stop the app.
        extra="ignore",
    )

    @field_validator("OPENAI_MODELS", "GEMINI_MODELS", "DEEPSEEK_MODELS", "OPENROUTER_MODELS", "REVIEW_FALLBACKS", "CORS_ORIGINS", mode="before")
    @classmethod
    def split_list(cls, value: Any) -> Any:
        if not isinstance(value, str):
            return value
        if value.strip().startswith("["):
            return json.loads(value)
        return [item.strip() for item in value.split(",") if item.strip()]

    @field_validator("REVIEW_FALLBACKS")
    @classmethod
    def fallbacks_are_pairs(cls, value: list[str]) -> list[str]:
        for entry in value:
            name, _, model = entry.partition(":")
            if not name or not model:
                raise ValueError(f"'{entry}' must be provider:model")
        return value

    @field_validator("API_KEY")
    @classmethod
    def api_key_is_long_enough(cls, value: str) -> str:
        if value and len(value) < 32:
            raise ValueError("API_KEY must have at least 32 characters")
        return value

    @model_validator(mode="after")
    def supabase_is_complete(self) -> "Settings":
        if bool(self.SUPABASE_URL) != bool(self.SUPABASE_PUBLISHABLE_KEY):
            raise ValueError("Set both SUPABASE_URL and SUPABASE_PUBLISHABLE_KEY, or neither")
        return self


settings = Settings()
