from __future__ import annotations

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", case_sensitive=False)

    service_name: str = "llm"
    log_level: str = "INFO"

    # --- DB ---
    database_url: str = Field(
        default="postgresql://incident:incident@postgres:5432/incident_db",
        description="asyncpg DSN; we INSERT into reports here",
    )

    # --- Anthropic (Claude) ---
    anthropic_api_key: str = ""
    # Optional override for the Anthropic-compatible endpoint (e.g. a proxy like
    # https://apistore.space/v1). Empty = official api.anthropic.com.
    anthropic_base_url: str = ""
    # Universal "use the deterministic local stub instead of a real call" toggle.
    # Named openai_* for backward compat with older .env files; controls the LLM
    # stub regardless of which provider is configured.
    openai_stub_mode: bool = True
    llm_model: str = "claude-sonnet-4-6"
    llm_temperature: float = 0.0
    llm_timeout_seconds: float = 45.0
    llm_max_retries: int = 1
    llm_max_output_tokens: int = 4096

    # --- Prompt versioning ---
    prompts_dir: str = "/app/prompts"
    prompt_version: str = "v1"

    # --- Telegram bot URL (we hand off the report after generation) ---
    telegram_send_url: str = "http://telegram-bot:8000/send"
    telegram_send_enabled: bool = True


settings = Settings()
