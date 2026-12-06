"""Application configuration loaded from environment variables."""

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Centralized configuration for ClipForge backend and workers."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    app_name: str = "ClipForge"
    app_env: Literal["development", "staging", "production", "test"] = "development"
    app_debug: bool = False
    api_base_url: str = "http://localhost:8000"
    frontend_origin: str = "http://localhost:5173"
    log_level: str = "INFO"

    # Security
    jwt_secret_key: str = Field(default="dev-insecure-change-me-at-least-32-bytes-long")
    jwt_algorithm: str = "HS256"
    access_token_expire_minutes: int = 15
    refresh_token_expire_days: int = 14
    token_encryption_key: str = ""

    # Database (defaults to local SQLite for zero-setup dev; Postgres in Docker/prod)
    database_url: str = "sqlite+aiosqlite:///./clipforge_dev.db"
    database_sync_url: str = "sqlite:///./clipforge_dev.db"

    # Redis & Celery
    redis_url: str = "redis://localhost:6379/0"
    celery_broker_url: str = "redis://localhost:6379/1"
    celery_result_backend: str = "redis://localhost:6379/2"
    celery_task_always_eager: bool = True

    # Storage
    storage_backend: Literal["local", "s3"] = "local"
    local_storage_root: Path = Path("./storage")
    max_upload_size_bytes: int = 10 * 1024 * 1024 * 1024  # 10 GB

    # Cloud AI Gateway
    ai_primary_provider: str = "gemini"
    ai_fallback_provider: str = "openai"
    ai_gateway_timeout_fast_s: int = 30
    ai_gateway_timeout_balanced_s: int = 45
    ai_gateway_timeout_reasoning_s: int = 60
    ai_gateway_max_retries: int = 3

    ai_model_tier_fast: str = "gemini-3.5-flash-lite"
    ai_model_tier_balanced: str = "gemini-3.5-flash-lite"
    ai_model_tier_reasoning: str = "gemini-3.5-flash-lite"
    ai_fallback_model_fast: str = "gpt-4o-mini"
    ai_fallback_model_balanced: str = "gpt-4o-mini"
    ai_fallback_model_reasoning: str = "gpt-4o"

    gemini_api_key: str = ""
    openai_api_key: str = ""
    anthropic_api_key: str = ""
    openai_compatible_base_url: str = ""
    openai_compatible_api_key: str = ""

    # Autonomy, Budget & Rate Governance
    default_job_max_cost_usd: float = 0.50
    default_job_max_tokens: int = 60000
    default_job_max_tool_calls: int = 120
    default_job_max_qc_revisions: int = 2
    default_org_max_concurrent_workflows: int = 2
    ai_provider_rpm_limit: int = 30
    ai_provider_tpm_limit: int = 100000

    # Media Processing
    whisper_model_size: str = "small"
    whisper_compute_type: str = "int8"
    ffmpeg_binary: str = "ffmpeg"
    ffprobe_binary: str = "ffprobe"
    ffmpeg_preset: str = "veryfast"
    render_concurrency: int = 2

    # Publishing
    enable_social_publishing: bool = False


@lru_cache
def get_settings() -> Settings:
    """Return cached settings instance."""
    return Settings()
