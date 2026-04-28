from __future__ import annotations

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime configuration for the context-collector service."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore", case_sensitive=False)

    service_name: str = "context-collector"
    log_level: str = "INFO"

    # --- DB (read-only role is enough for this service) ---
    database_url: str = Field(
        default="postgresql://incident:incident@postgres:5432/incident_db",
        description="asyncpg DSN; we only SELECT from incidents/runbook_chunks here",
    )

    # --- Loki ---
    loki_url: str = "http://loki:3100"
    loki_query_lookback_minutes: int = 15
    loki_max_lines: int = 200

    # --- Prometheus ---
    prometheus_url: str = "http://prometheus:9090"
    prometheus_lookback_minutes: int = 15
    prometheus_step_seconds: int = 30

    # --- RAG ---
    rag_top_k: int = 5
    rag_min_similarity: float = 0.0  # 0 = take top-k unconditionally

    # --- Per-source timeouts (asyncio.wait_for) ---
    source_timeout_seconds: float = 30.0

    # --- Token budget for the assembled bundle (rough char-budget) ---
    bundle_char_budget: int = 8000

    # --- OpenAI (only used for embedding the query; can run in stub) ---
    openai_api_key: str = ""
    openai_stub_mode: bool = True


settings = Settings()
