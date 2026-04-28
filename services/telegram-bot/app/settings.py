from __future__ import annotations

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", case_sensitive=False)

    service_name: str = "telegram-bot"
    log_level: str = "INFO"

    # --- DB (read-only) ---
    database_url: str = Field(
        default="postgresql://incident:incident@postgres:5432/incident_db",
        description="asyncpg DSN; we SELECT from incidents/reports",
    )

    # --- Telegram ---
    telegram_bot_token: str = ""
    telegram_chat_id: str = ""
    telegram_dry_run: bool = True
    dry_run_path: str = "/tmp/sent.json"

    # --- Polling ---
    polling_enabled: bool = True


settings = Settings()
