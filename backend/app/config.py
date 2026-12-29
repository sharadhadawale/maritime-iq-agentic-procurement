"""Settings, read from environment variables or the repository's .env file."""

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=REPO_ROOT / ".env", env_prefix="ERP_", extra="ignore"
    )

    # Safe by default: demo sign-in exists only when this is explicitly "local".
    environment: Literal["local", "test", "production"] = "production"
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"

    # Required, with no default, so the API cannot start on a known secret.
    jwt_secret: SecretStr = Field(min_length=32)
    jwt_ttl_minutes: int = Field(default=60, ge=1, le=720)

    mongo_uri: SecretStr = SecretStr("mongodb://localhost:27017/?directConnection=true")
    sqlserver_host: str = "localhost"
    sqlserver_port: int = 1433
    rabbitmq_host: str = "localhost"
    rabbitmq_port: int = 5672
    postgres_host: str = "localhost"
    postgres_port: int = 5432
    health_timeout_seconds: float = Field(default=2.0, gt=0, le=10)

    model_provider: Literal["mock", "claude"] = "mock"
    otel_console: bool = False


@lru_cache
def get_settings() -> Settings:
    return Settings()
