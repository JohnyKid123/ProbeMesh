"""Application settings loaded from environment variables."""

from pydantic import AliasChoices, Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime configuration for the ProbeMesh API and workers."""

    model_config = SettingsConfigDict(
        env_prefix="PROBEMESH_",
        env_file=".env",
        extra="ignore",
        populate_by_name=True,
    )

    app_name: str = "ProbeMesh"
    database_url: str = Field(
        default="sqlite+aiosqlite:///./probemesh.db",
        validation_alias=AliasChoices("DATABASE_URL", "PROBEMESH_DATABASE_URL"),
    )
    scheduler_enabled: bool = True
    scheduler_tick_seconds: float = 1.0
    probe_concurrency: int = 20
    webhook_max_attempts: int = 4
    webhook_retry_base_seconds: float = 0.25
    webhook_timeout_seconds: float = 5.0
    result_retention_days: int = 31
    slo_fast_window_seconds: int = 3600
    slo_slow_window_seconds: int = 21600
    slo_fast_burn_threshold: float = 14.4
    slo_slow_burn_threshold: float = 6.0
