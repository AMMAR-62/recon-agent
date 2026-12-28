from functools import lru_cache
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application settings loaded from environment variables."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    APP_NAME: str = "ReconAgent"
    APP_ENV: str = "development"
    DEBUG: bool = False
    API_PREFIX: str = "/api/v1"
    CORS_ORIGINS: list[str] = Field(
        default_factory=lambda: ["http://localhost:5173", "http://127.0.0.1:5173", "*"]
    )

    # Database (Neon Serverless PostgreSQL compatible)
    DATABASE_URL: str = (
        "postgresql+asyncpg://postgres:postgres@localhost:5432/reconagent"
    )
    DB_POOL_SIZE: int = 5
    DB_MAX_OVERFLOW: int = 0
    DB_POOL_RECYCLE: int = 300
    DB_POOL_PRE_PING: bool = True

    # Redis (Upstash / local Redis)
    REDIS_URL: str = "redis://localhost:6379/0"

    # LLM & Deterministic Demo Mode
    DEMO_MODE: bool = True
    LLM_PROVIDER: Literal["gemini", "groq", "openai"] = "gemini"
    GEMINI_API_KEY: str = ""
    GEMINI_MODEL: str = "gemini-2.0-flash"
    GROQ_API_KEY: str = ""
    GROQ_MODEL: str = "llama-3.3-70b-versatile"
    OPENAI_API_KEY: str = ""
    OPENAI_MODEL: str = "gpt-4o-mini"

    # Internal Mock Gateway Base URL (self-calls or internal ASGI)
    GATEWAY_BASE_URL: str = "http://127.0.0.1:8000"
    GATEWAY_TIMEOUT_SECONDS: float = 5.0
    GATEWAY_MAX_RETRIES: int = 3

    # Financial Guardrails
    HIGH_VALUE_THRESHOLD_INR: str = "50000.00"
    DEFAULT_MDR_RATE: str = "0.0200"  # 2.00%
    DEFAULT_GST_RATE: str = "0.1800"  # 18.00%


@lru_cache
def get_settings() -> Settings:
    """Return cached application settings."""
    return Settings()
