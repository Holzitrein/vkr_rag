from __future__ import annotations

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", case_sensitive=False)

    service_name: str = "ingest"
    log_level: str = "INFO"

    database_url: str = Field(
        default="postgresql+asyncpg://incident:incident@postgres:5432/incident_db",
        description="Async SQLAlchemy URL (asyncpg driver)",
    )

    n8n_webhook_url: str = Field(
        default="http://n8n:5678/webhook/incident",
        description="Where outbox worker posts incident notifications",
    )

    webhook_secret: str = Field(
        default="",
        description="HMAC-SHA256 secret; empty disables verification",
    )

    outbox_poll_interval_seconds: float = 2.0
    outbox_max_attempts: int = 10
    outbox_backoff_base_seconds: float = 2.0
    outbox_backoff_max_seconds: float = 60.0


settings = Settings()
