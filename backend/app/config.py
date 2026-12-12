"""Application settings, loaded from the project-root .env file."""

from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=PROJECT_ROOT / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # LLM provider (OpenRouter, OpenAI-compatible API)
    llm_api_key: str = Field(default="", repr=False)
    llm_base_url: str = "https://openrouter.ai/api/v1"
    llm_model: str = "~deepseek/deepseek-flash-latest"
    # Comma-separated models tried in order if the primary one keeps failing.
    llm_fallback_models: str = "deepseek/deepseek-v4.1-flash,deepseek/deepseek-v4-flash"
    llm_timeout_seconds: float = 120.0
    llm_max_retries: int = 3

    # Storage
    data_dir: Path = PROJECT_ROOT / "data"

    @property
    def fallback_models(self) -> list[str]:
        return [m.strip() for m in self.llm_fallback_models.split(",") if m.strip()]

    @property
    def usage_log_path(self) -> Path:
        return self.data_dir / "llm_usage.jsonl"


@lru_cache
def get_settings() -> Settings:
    return Settings()
